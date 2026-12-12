# Guide de profilage (fork perf)

Ce guide dit quoi lancer pour mesurer les performances de Horimist, sur quelles scènes, et quoi renvoyer. Les
outils intégrés sont désactivés par défaut ; ils ne s'activent que par `totk.ini` (section `[diagnostics]`) ou par
variable d'environnement, sans toucher aux sauvegardes.

## 1. Les trois outils intégrés

| Réglage (`totk.ini`) | Variable | Ce qu'il produit |
|---|---|---|
| `frame_csv = 1` | `TOTK_FRAME_CSV=1` ou un chemin | `perf/frames-<date>.csv` à côté de `totk.exe` : une ligne par image présentée (durée, attentes du thread de rendu : pacing, fence, pipeline, traduction de shader, texture ; temps de replay ; temps GPU). À la fermeture : moyenne, 1 % low, 0,1 % low, p95/p99/p99.9, pire image, saccades/minute dans `logs/totk.log` et `<nom>-summary.txt`. |
| `gpu_pass_times = 1` | `TOTK_GPU_PASS_TIMES=1` (`N` = 1 image sur N, `all` = toutes) | Timestamps Vulkan autour de chaque passe de rendu et dispatch compute. `<nom>-passes.csv` (une ligne par passe des images échantillonnées) et `<nom>-pass-summary.csv` : les « formes » de passe (taille, formats, shaders) classées par temps GPU total. Le top 12 est aussi dans le log. |
| `gpu_labels = 1` | `TOTK_GPU_LABELS=1` | Marqueurs `VK_EXT_debug_utils` autour des mêmes passes : `P12 2560x1440 rgba8,r11g11b10f+d32f vs:… fs:…` (passe n°12 de la soumission, taille, formats des cibles, identifiants des shaders du premier draw) et `CS3 80x45x1 cs:…` pour un dispatch. Visibles dans Nsight Graphics, Nsight Systems et RenderDoc. |

Les noms de passe sont descriptifs, pas sémantiques : le moteur ne nous dit pas « ombres » ou « G-buffer ». Indices
(à confirmer, ce sont des hypothèses) : une passe carrée 4096²/8192² en `d16` sans couleur ressemble à une carte
d'ombre ; une passe à 5-8 cibles à la résolution de la scène ressemble au G-buffer ; `r11g11b10f` à la résolution de
sortie est la lumière / le post-traitement.

### Lancement le plus simple

```powershell
powershell -ExecutionPolicy Bypass -File tools\profile_run.ps1 -GameDir "C:\Claude\Zelda TOTK Hori's recomp\Zelda TOTK fork" -Tag village
```

Le script active le CSV, les temps par passe (1 image sur 30) et `trace = perf` pour cette seule partie, lance le jeu,
attend que vous quittiez, copie le log à côté du CSV et affiche le rapport. Ajoutez `-Labels` pour une session de
capture Nsight/RenderDoc.

Analyse et comparaison A/B (original contre fork, ou option activée contre désactivée) :

```powershell
py tools\frametime_report.py perf\village-A.csv perf\village-B.csv --from 10 --to 70 --passes 10
```

`--from/--to` sont des secondes de jeu depuis le chargement de la sauvegarde : comparez la même fenêtre.

### Comparer avec l'exe d'origine

L'exe d'origine (`Zelda TOTK recompiled\totk.exe`) n'a pas ces outils. Pour une comparaison équitable :

- soit comparer le fork « instrumentation seule » (premier commit de la branche) au fork optimisé, avec le CSV des deux ;
- soit utiliser un outil externe qui marche sur les deux exes : **PresentMon** ou **CapFrameX** (gratuits, ils lisent
  les présentations via ETW), ou **NVIDIA FrameView**. Même scène, même durée, mêmes réglages `totk.ini`.
- l'exe d'origine écrit aussi toutes les 60 s une ligne `frametime:` (moyenne, 1 % low) dans `logs/totk.log`.

Les deux dossiers ont chacun leur `totk.ini`, leur cache de pipelines et leur dossier `profile` : copiez la même
sauvegarde (`profile/save/...`) et les mêmes réglages dans les deux avant de comparer.

## 2. Outils externes

| Outil | Pour quoi | Comment |
|---|---|---|
| **Nsight Systems** | Savoir si on est limité CPU ou GPU ; voir les threads (jeu, replay, recorder, workers de pipeline), les `vkQueueSubmit`, les attentes et les trous GPU. | Nouvelle session, cible `totk.exe`, cocher *Vulkan API trace*, *Vulkan GPU workload trace* et *CPU sampling* ; durée 10 s lancée par délai (≈ 60 s, une fois en jeu). Avec `gpu_labels = 1` les passes apparaissent dans la ligne GPU. Renvoyer le `.nsys-rep`. |
| **Nsight Graphics** (Frame Profiler / GPU Trace) | Coût de chaque passe, limiteurs matériels (SM, mémoire, ROP), occupation. | Lancer `totk.exe` depuis Nsight Graphics avec `gpu_labels = 1`, capturer une image en jeu (*GPU Trace*). Renvoyer la capture ou des captures d'écran du *Range Profiler* trié par durée. |
| **RenderDoc** | Inspecter une image passe par passe. | La doc du projet indique que RenderDoc masque `VK_EXT_external_memory_host` : le jeu passe alors en « shadow storage » (plus lent, chemin peu testé). Utile pour voir les passes, pas pour mesurer. |
| **PresentMon / CapFrameX** | Frametimes indépendants du jeu, valables pour l'exe d'origine. | Capturer 60 s sur `totk.exe`. |

## 3. Scènes à tester

Faites chaque scène avec les deux exes, deux fois chacun, 60-90 s, sans toucher aux réglages entre les passages.
Gardez une sauvegarde par scène (copiez `profile/save/<id>/` dans un dossier à part) pour repartir du même endroit.

1. **Zone ouverte** : la plaine du Prélude ou Hyrule central en plein jour, tourner la caméra 360° puis courir tout droit
   20 s (streaming de terrain).
2. **Village** : Cocorico (Kakariko) ou Tarrey Town, au centre, avec PNJ ; tourner la caméra.
3. **Grotte / Profondeurs** : une grotte puis les Profondeurs avec une graine de lumière (éclairage dynamique, peu de
   CPU de streaming).
4. **Combat** : un camp de Bokoblins ou un Lynel, avec Amalgame/Infusion et explosions (particules, physique).
5. **Saccades** : téléportation vers un sanctuaire jamais visité, ouverture de la carte, du menu, première fois dans
   une zone (compilation de pipelines, chargement de textures).

Notez pour chaque essai : la résolution (`output_res`, `render_scale`), DLSS/FSR, la limite de FPS (`fps_limit`/60/144)
et si VSync est actif. **Pour mesurer le gain d'optimisations, montez la limite de FPS** (144 ou illimité) : à 60 fps
avec un RTX 5070 le jeu attend surtout le pacing et les écarts ne se voient que sur les 1 % low.

## 4. Quoi me renvoyer

Pour chaque essai, le dossier `perf/` produit par `profile_run.ps1` :

- `<tag>-<date>.csv`, `-summary.txt`, `-pass-summary.csv` (le `-passes.csv` seulement si je le demande, il est gros) ;
- `<tag>-<date>.log` (copie de `logs/totk.log`), qui contient les lignes `perf: ... bound: gpu|cpu|pace`,
  `frametime:` et les statistiques de pipelines ;
- en option, une capture Nsight Systems de 10 s en zone ouverte et en village ;
- votre `totk.ini` s'il diffère du défaut.

Aucun de ces fichiers ne contient de données du jeu ni vos clés. Les `.log` peuvent contenir des chemins de dossiers
locaux.
