// The blurred game behind the F1 menu (vk.h vk_blur_record). While the menu is open or still fading, the game's picture
// (after the colour adjustment, vk_color.c) is blurred by a separable Gaussian whose sigma follows the menu's veil:
// 10 pixels per 1080 lines when open, as the menu prototype's backdrop (docs/superpowers/specs/
// 2026-12-11-f1-menu-prototype.html, CSS blur(10px) saturate(.8)). The menu is then drawn over it. With the menu
// closed nothing is recorded; on an HDR10 swapchain the PQ encode keeps its place and the menu's veil only dims.
//
// Two compute passes (shaders/menu_blur.comp): the picture along x into a temporary RGBA16F image, that along y into
// the output, both at the crop's size; the output takes the picture's place for FSR or the blit. As in vk_color.c, the
// source view of slot s is destroyed when slot s records again (present_image has waited for that slot's fence), the
// two images are shared by all slots, and each frame's first barriers order them after the previous frame's reads.
#include "vk.h"

#include <math.h>

#include "host.h"
#include "menu_blur_spv.h"
#include "vk_dlssg.h"   // vk_sl: DLSS-G's Streamline sees every device wait

#define SLOTS 8

static struct {
    int tried, ok;
    PFN_vkCmdPushDescriptorSetKHR push;
    VkDescriptorSetLayout dsl;
    VkPipelineLayout layout;
    VkPipeline pipe;
    VkSampler sampler;
    VkImage img[2];                // 0 the pass along x, 1 the output; RGBA16F at the crop size
    VmaAllocation alloc[2];
    VkImageView view[2];
    uint32_t w, h;
    VkImageView src_view[SLOTS];   // the source view each slot's last frame read
} B;

static int init(VkCtx *c) {
    B.tried = 1;
    B.push = (PFN_vkCmdPushDescriptorSetKHR)vkGetDeviceProcAddr(c->device, "vkCmdPushDescriptorSetKHR");
    VkDescriptorSetLayoutBinding b[2] = {
        {.binding = 0, .descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, .descriptorCount = 1,
         .stageFlags = VK_SHADER_STAGE_COMPUTE_BIT},
        {.binding = 1, .descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, .descriptorCount = 1,
         .stageFlags = VK_SHADER_STAGE_COMPUTE_BIT}};
    VkDescriptorSetLayoutCreateInfo dci = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO,
                                           .flags = VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT_KHR,
                                           .bindingCount = 2, .pBindings = b};
    VkPushConstantRange pr = {VK_SHADER_STAGE_COMPUTE_BIT, 0, 32};
    VkPipelineLayoutCreateInfo li = {.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO, .setLayoutCount = 1,
                                     .pSetLayouts = &B.dsl, .pushConstantRangeCount = 1, .pPushConstantRanges = &pr};
    VkSamplerCreateInfo si = {.sType = VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO, .magFilter = VK_FILTER_LINEAR,
                              .minFilter = VK_FILTER_LINEAR, .mipmapMode = VK_SAMPLER_MIPMAP_MODE_NEAREST,
                              .addressModeU = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE,
                              .addressModeV = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE,
                              .addressModeW = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE, .maxLod = 0};
    VkShaderModuleCreateInfo mi = {.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO, .codeSize = sizeof menu_blur_spv,
                                   .pCode = menu_blur_spv};
    VkShaderModule m = VK_NULL_HANDLE;
    if (!B.push || vkCreateDescriptorSetLayout(c->device, &dci, NULL, &B.dsl) != VK_SUCCESS ||
        vkCreatePipelineLayout(c->device, &li, NULL, &B.layout) != VK_SUCCESS ||
        vkCreateSampler(c->device, &si, NULL, &B.sampler) != VK_SUCCESS ||
        vkCreateShaderModule(c->device, &mi, NULL, &m) != VK_SUCCESS) {
        rt_log("vk: menu blur off (the menu only dims the game): its pipeline could not be created");
        return 0;
    }
    VkComputePipelineCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO,
                                      .stage = {.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,
                                                .stage = VK_SHADER_STAGE_COMPUTE_BIT, .module = m, .pName = "main"},
                                      .layout = B.layout};
    VkResult r = vkCreateComputePipelines(c->device, VK_NULL_HANDLE, 1, &ci, NULL, &B.pipe);
    vkDestroyShaderModule(c->device, m, NULL);
    if (r != VK_SUCCESS) {
        rt_log("vk: menu blur off (the menu only dims the game): its pipeline could not be created");
        return 0;
    }
    return B.ok = 1;
}

static void free_images(VkCtx *c) {
    for (int i = 0; i < 2; i++) {
        if (B.view[i]) vkDestroyImageView(c->device, B.view[i], NULL);
        if (B.img[i]) vmaDestroyImage(c->vma, B.img[i], B.alloc[i]);
        B.view[i] = VK_NULL_HANDLE, B.img[i] = VK_NULL_HANDLE;
    }
    B.w = B.h = 0;
}

static int ensure_images(VkCtx *c, uint32_t w, uint32_t h) {
    if (B.img[1] && B.w == w && B.h == h) return 1;
    // another crop size (a resolution change): earlier presents may still read the old images
    vk_queue_lock();
    vk_sl.DeviceWaitIdle(c->device);
    vk_queue_unlock();
    free_images(c);
    for (int i = 0; i < 2; i++) {
        VkImageCreateInfo ii = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D,
                                .format = VK_FORMAT_R16G16B16A16_SFLOAT, .extent = {w, h, 1}, .mipLevels = 1,
                                .arrayLayers = 1, .samples = VK_SAMPLE_COUNT_1_BIT, .tiling = VK_IMAGE_TILING_OPTIMAL,
                                .usage = VK_IMAGE_USAGE_STORAGE_BIT | VK_IMAGE_USAGE_SAMPLED_BIT |
                                         VK_IMAGE_USAGE_TRANSFER_SRC_BIT};
        VmaAllocationCreateInfo ai = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE};
        if (vmaCreateImage(c->vma, &ii, &ai, &B.img[i], &B.alloc[i], NULL) != VK_SUCCESS) {
            B.img[i] = VK_NULL_HANDLE;
            free_images(c);
            return 0;
        }
        VkImageViewCreateInfo vi = {.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO, .image = B.img[i],
                                    .viewType = VK_IMAGE_VIEW_TYPE_2D, .format = VK_FORMAT_R16G16B16A16_SFLOAT,
                                    .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
        if (vkCreateImageView(c->device, &vi, NULL, &B.view[i]) != VK_SUCCESS) {
            B.view[i] = VK_NULL_HANDLE;
            free_images(c);
            return 0;
        }
    }
    B.w = w, B.h = h;
    return 1;
}

static void barrier(VkCommandBuffer cb, VkImage img, VkImageLayout from, VkPipelineStageFlags2 ss, VkAccessFlags2 sa,
                    VkPipelineStageFlags2 ds, VkAccessFlags2 da) {
    VkImageMemoryBarrier2 b = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2, .srcStageMask = ss, .srcAccessMask = sa,
                               .dstStageMask = ds, .dstAccessMask = da, .oldLayout = from,
                               .newLayout = VK_IMAGE_LAYOUT_GENERAL, .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                               .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .image = img,
                               .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
    VkDependencyInfo d = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 1,
                          .pImageMemoryBarriers = &b};
    vkCmdPipelineBarrier2(cb, &d);
}

// One direction: from the view `in` (rectangle at off, the crop's size) into image `out`.
static void pass(VkCommandBuffer cb, VkImageView in, int out, const int off[2], float dx, float dy, float sigma,
                 float saturation) {
    VkDescriptorImageInfo ii = {B.sampler, in, VK_IMAGE_LAYOUT_GENERAL},
                          oi = {VK_NULL_HANDLE, B.view[out], VK_IMAGE_LAYOUT_GENERAL};
    VkWriteDescriptorSet w[2] = {
        {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstBinding = 0, .descriptorCount = 1,
         .descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, .pImageInfo = &ii},
        {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstBinding = 1, .descriptorCount = 1,
         .descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, .pImageInfo = &oi}};
    rec_push(B.push, cb, VK_PIPELINE_BIND_POINT_COMPUTE, B.layout, 0, 2, w);
    struct { int32_t offset[2], size[2]; float dir[2], sigma, saturation; } pc = {
        {off[0], off[1]}, {(int32_t)B.w, (int32_t)B.h}, {dx, dy}, sigma, saturation};
    vkCmdPushConstants(cb, B.layout, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof pc, &pc);
    vkCmdDispatch(cb, (B.w + 7) / 8, (B.h + 7) / 8, 1);
}

VkImage vk_blur_record(VkCommandBuffer cb, unsigned slot, VkImage src, VkFormat fmt, const int crop[4], float amount) {
    if (!(amount > 0)) return VK_NULL_HANDLE;
    VkCtx *c = vk_ctx();
    if (!B.tried) init(c);
    if (!B.ok || !ensure_images(c, (uint32_t)crop[2], (uint32_t)crop[3])) return VK_NULL_HANDLE;
    slot %= SLOTS;
    if (B.src_view[slot]) vkDestroyImageView(c->device, B.src_view[slot], NULL);
    VkImageViewCreateInfo vi = {.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO, .image = src,
                                .viewType = VK_IMAGE_VIEW_TYPE_2D, .format = fmt,
                                .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
    if (vkCreateImageView(c->device, &vi, NULL, &B.src_view[slot]) != VK_SUCCESS) {
        B.src_view[slot] = VK_NULL_HANDLE;
        return VK_NULL_HANDLE;
    }
    if (amount > 1) amount = 1;
    float sigma = 10.0f * amount * (float)crop[3] / 1080.0f, saturation = 1.0f - 0.2f * amount;
    const VkPipelineStageFlags2 CS = VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, ALL = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT;
    // the source's writes are visible; last frame's reads of both images are done (UNDEFINED: their old content goes)
    barrier(cb, src, VK_IMAGE_LAYOUT_GENERAL, ALL, VK_ACCESS_2_MEMORY_WRITE_BIT, CS, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
    barrier(cb, B.img[0], VK_IMAGE_LAYOUT_UNDEFINED, ALL, 0, CS, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT);
    barrier(cb, B.img[1], VK_IMAGE_LAYOUT_UNDEFINED, ALL, 0, CS, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT);
    vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_COMPUTE, B.pipe);
    const int zero[2] = {0, 0};
    pass(cb, B.src_view[slot], 0, crop, 1, 0, sigma, 1);
    barrier(cb, B.img[0], VK_IMAGE_LAYOUT_GENERAL, CS, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT, CS,
            VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
    pass(cb, B.view[0], 1, zero, 0, 1, sigma, saturation);
    // later submissions that write the source wait for this read; FSR and the blit read the output
    barrier(cb, src, VK_IMAGE_LAYOUT_GENERAL, CS, 0, ALL, 0);
    barrier(cb, B.img[1], VK_IMAGE_LAYOUT_GENERAL, CS, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT, ALL,
            VK_ACCESS_2_MEMORY_READ_BIT);
    return B.img[1];
}

void vk_blur_release(void) {
    VkCtx *c = vk_ctx();
    for (int i = 0; i < SLOTS; i++)
        if (B.src_view[i]) vkDestroyImageView(c->device, B.src_view[i], NULL), B.src_view[i] = VK_NULL_HANDLE;
    free_images(c);
    if (B.pipe) vkDestroyPipeline(c->device, B.pipe, NULL);
    if (B.sampler) vkDestroySampler(c->device, B.sampler, NULL);
    if (B.layout) vkDestroyPipelineLayout(c->device, B.layout, NULL);
    if (B.dsl) vkDestroyDescriptorSetLayout(c->device, B.dsl, NULL);
    B.pipe = VK_NULL_HANDLE, B.sampler = VK_NULL_HANDLE, B.layout = VK_NULL_HANDLE, B.dsl = VK_NULL_HANDLE;
    B.tried = B.ok = 0;
}
