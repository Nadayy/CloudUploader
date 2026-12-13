# Cloud Uploader

Envoyez n'importe quel fichier dans le nuage et partagez son lien de téléchargement, tout depuis votre clavier. Les serveurs anonymes ne demandent ni compte ni clé API. Et si vous préférez un lien permanent, vous pouvez utiliser votre propre compte Dropbox.

## Utilisation

Tout commence par un seul raccourci : **NVDA+alt+o**. Il ouvre un menu avec :

- **Téléverser un fichier** — collez le chemin d'un fichier, d'un dossier ou un lien YouTube dans la zone, ou appuyez sur Parcourir pour choisir un fichier ; vous pouvez aussi appuyer sur Ctrl+V dans la zone pour coller un fichier copié dans l'Explorateur ; rien n'est jamais rempli automatiquement ; un lien YouTube collé télécharge seulement son audio directement, puis choisissez un serveur de téléversement et une durée de conservation.
- **Enregistrer** — enregistrez un nouveau clip (microphone, audio de l'ordinateur, ou les deux), puis choisissez un serveur de téléversement et une durée de conservation.
- **Enregistrement en arrière-plan** — démarre un enregistrement sans fenêtre (utilise votre source et vos appareils par défaut). Appuyez de nouveau sur NVDA+alt+o (pas besoin d'ouvrir le menu) pour l'arrêter et ouvrir la boîte de dialogue d'enregistrement habituelle pour prévisualiser, modifier et téléverser.
- **Historique** — parcourez votre historique des téléversements. Entrée ouvre les options : Copier le lien, Ouvrir dans le navigateur, Retirer le lien de l'historique ; Ctrl+C copie le lien directement ; la touche Suppr retire aussi un lien. Retirer un lien demande toujours d'abord : pour les hébergeurs normaux, il demande confirmation, et le fichier restera sur le serveur jusqu'à son expiration ; pour les liens Dropbox, il demande si vous voulez supprimer le fichier de Dropbox ou seulement retirer le lien de l'historique. Seuls les téléversements Dropbox peuvent être supprimés du serveur : pour ceux-là, les options ont aussi « Supprimer de Dropbox », qui supprime le fichier de votre Dropbox et le lien cesse de fonctionner. Les autres hébergeurs ne laissent pas Cloud Uploader supprimer votre fichier, alors il reste sur leur serveur jusqu'à son expiration ou jusqu'à ce qu'ils le retirent. Les liens expirés disparaissent de la liste automatiquement.

La lettre soulignée de chaque élément du menu (T, E, A, H) peut être pressée directement une fois le menu ouvert, comme dans n'importe quel menu Windows. Échap ferme le menu sans rien faire.

Un seul raccourci est assigné par défaut, pour éviter les conflits avec les commandes de NVDA ou d'autres modules. Chaque élément du menu peut aussi être atteint comme sa propre commande assignable séparément depuis la boîte de dialogue Gestes de commandes de NVDA (NVDA+N → Préférences → Gestes de commandes → Cloud Uploader) — y compris « Enregistrer » seul, pour un raccourci d'enregistrement direct sans ouvrir le menu d'abord.

Chacun des éléments « Enregistrer », « Enregistrement en arrière-plan » et « Historique » peut être masqué du menu NVDA+alt+o individuellement dans les réglages, par exemple si vous lui avez donné son propre raccourci et n'avez pas besoin qu'il encombre le menu, ou si vous ne l'utilisez tout simplement pas. Si les trois sont masqués, NVDA+alt+o saute le menu entièrement et va directement au choix d'un fichier à téléverser.

### Liens YouTube

Lorsque vous choisissez « Téléverser un fichier », une zone s'ouvre. Collez le chemin d'un fichier, d'un dossier ou un lien YouTube, ou appuyez sur Parcourir pour choisir un fichier. Si vous avez copié un fichier dans l'Explorateur, appuyez sur Ctrl+V dans la zone pour coller son chemin ; rien n'est jamais rempli automatiquement. Un lien YouTube collé télécharge seulement l'audio directement, sans jamais passer par le sélecteur de fichiers, puis le téléverse comme n'importe quel autre fichier. Le sélecteur de fichiers sert seulement à parcourir vos fichiers. Par défaut, il convertit l'audio en MP3 avec ffmpeg d'abord; vous pouvez désactiver cela dans les réglages (« Convertir l'audio YouTube en MP3 »), et alors l'audio est téléversé tel que téléchargé, généralement en Opus dans un fichier .webm, et ffmpeg n'est alors pas nécessaire du tout. Les fichiers téléchargés sont enregistrés dans Musique/CloudUploader/downloads, séparément de vos enregistrements de microphone. La première fois que vous faites cela, il demande avant de télécharger yt-dlp, un petit outil gratuit qui effectue le téléchargement proprement dit, depuis GitHub; yt-dlp est conservé séparément du module afin qu'il puisse se mettre à jour lui-même chaque fois que les changements de YouTube le cassent. Vous pouvez aussi vérifier vous-même les mises à jour de yt-dlp depuis les réglages. Télécharger depuis YouTube va à l'encontre des conditions d'utilisation de YouTube, et certaines vidéos (par exemple celles avec restriction d'âge) ne peuvent pas du tout être téléchargées. Sur Windows 7, le module utilise une version de yt-dlp pour Windows 7 provenant d'un fork non officiel, maintenue à jour pour les anciens Windows, ainsi que QuickJS, un petit outil supplémentaire qu'il télécharge depuis GitHub et configure la première fois que vous collez un lien YouTube; ensemble, ils gèrent le YouTube d'aujourd'hui. Si cette version ne peut pas être téléchargée, il se rabat sur yt-dlp 2024.09.27, la version officielle la plus récente qui fonctionne encore sur Windows 7, qui est ancienne et peut échouer sur des vidéos que le yt-dlp le plus récent gère.

### ffmpeg

ffmpeg est l'outil gratuit que Cloud Uploader utilise pour encoder les enregistrements en MP3 ou FLAC et pour convertir l'audio YouTube en MP3. S'il n'est pas installé, Cloud Uploader proposera de le télécharger pour vous (environ 120 Mo, depuis gyan.dev) lorsque vous en aurez besoin, ou vous pouvez le télécharger vous-même depuis les réglages, où vous pouvez aussi voir quelle version est installée, une fois qu'elle a été vérifiée. Si vous refusez le téléchargement, l'audio YouTube est quand même téléchargé dans son format d'origine (généralement Opus) et téléversé tel quel, même si la case « Convertir l'audio YouTube en MP3 » est cochée.

### Enregistrement

La boîte de dialogue d'enregistrement vous permet de capturer le microphone, l'audio de l'ordinateur, ou les deux ensemble, avec aperçu, annuler/rétablir, suppression des silences, réduction du bruit, normalisation du volume, et (avec les deux sources) des curseurs de volume séparés. Les enregistrements sont encodés en MP3, WAV ou FLAC (via ffmpeg) avant le téléversement, selon vos réglages.

## Serveurs de téléversement

Les fichiers sont téléversés anonymement vers le serveur de votre choix :

| Serveur | Type de lien | Conservation |
|---|---|---|
| Litterbox (catbox.moe) | Téléchargement direct | 1 heure à 3 jours, à votre choix |
| Gofile | Page de téléchargement | ~10 jours |
| Catbox (catbox.moe) | Téléchargement direct | Permanente |
| Filebin | Page de téléchargement | ~6 jours |
| Uguu | Téléchargement direct | ~48 heures |
| Buzzheavier | Page de téléchargement (pas un lien direct) | 15 jours, +3 jours par téléchargement, jusqu'à 45 |
| x0.at | Téléchargement direct | 3 à 100 jours, selon la taille du fichier |
| temp.sh | Page de téléchargement (pas un lien direct) | 3 jours |
| tmpfile.link | Téléchargement direct | 7 jours |
| Dropbox (votre propre compte) | Téléchargement direct | Permanent, jusqu'à suppression |

## Conditions d'utilisation et utilisation acceptable

**Chaque serveur listé ci-dessus est un service tiers gratuit et indépendant, et non quelque chose que ce module exploite lui-même.** Chacun a ses propres règles sur la taille des fichiers, le contenu autorisé et ce qui se passe si ces règles sont enfreintes. Ce module ne vérifie pas le contenu des fichiers et n'applique pas ces règles pour vous — c'est votre responsabilité de respecter les conditions de chaque serveur. Un résumé, en date de 2026 :

- **Litterbox / Catbox** (catbox.moe) : Catbox limite les fichiers à 200 Mo; Litterbox (temporaire) autorise jusqu'à 1 Go. Les deux interdisent les fichiers `.exe`, `.scr`, `.cpl`, `.doc*` et `.jar`, et bannissent le matériel d'abus sexuel sur mineurs, les logiciels malveillants, les épisodes complets piratés de télévision/dessins animés, et le gore extrême. L'utilisation commerciale (par exemple comme CDN ou hébergeur d'images pour le commerce électronique) nécessite une approbation préalable. Les violations entraînent la suppression du fichier et **le blocage de votre adresse IP** sur le service.
- **Gofile** : aucune limite officielle publiée par fichier, mais les comptes gratuits ont une allocation de trafic (historiquement autour de 100 Go/mois) et sont limités en débit par point de terminaison — dépasser les limites peut renvoyer des erreurs ou déclencher un **blocage temporaire de l'IP**. Les fichiers gratuits sont généralement conservés environ 10 jours sauf s'ils sont téléchargés; le contenu qui viole leurs conditions peut être supprimé et les comptes restreints.
- **Filebin** : pas de limite fixe par fichier, mais le service a une limite globale de capacité de stockage et rejettera les nouveaux téléversements quand il sera plein. Les adresses IP sont journalisées pour la gestion des abus et **peuvent être partagées avec les forces de l'ordre sur demande**; les IP qui téléversent du contenu malveillant sont bloquées. Le contenu n'est pas modéré automatiquement, mais il est censé respecter les conditions (pas de contenu illégal, protégé par le droit d'auteur ou malveillant).
- **Uguu** : taille maximale de 128 Mio sur l'instance officielle, avec une courte expiration automatique (quelques heures à quelques jours). Les logiciels malveillants sont explicitement interdits. Les retraits pour droit d'auteur passent par abuse@pomf.se.
- **Buzzheavier** : pas de limite fixe de taille de fichier, et il conserve le nom d'origine de votre fichier. Les fichiers gratuits commencent à 15 jours et chaque téléchargement ajoute 3 jours (jusqu'à 45). Le lien que Cloud Uploader vous donne ouvre une page de téléchargement, sur laquelle se trouve le lien direct. **x0.at** : taille maximale de 1 Gio, lien direct, conserve le nom de votre fichier (nettoyé), et conserve les fichiers de 3 à 100 jours selon leur taille. Les deux sont des services gratuits et indépendants avec leurs propres règles contre les abus; les violations peuvent entraîner la suppression des fichiers et **le blocage de votre IP**. Il n'y a aucun moyen de choisir la durée de conservation d'un fichier sur l'un ou l'autre.
- **temp.sh** : taille maximale de 4 Go; les fichiers expirent après 3 jours. Le lien que Cloud Uploader vous donne ouvre une page de téléchargement, pas un lien direct. temp.sh ne publie aucune condition d'utilisation et n'énonce aucune règle de contenu.
- **tmpfile.link** : taille maximale de 100 Mo; les téléversements anonymes sont supprimés après 7 jours. Interdits : le contenu illégal, le matériel protégé par le droit d'auteur que vous n'avez pas le droit de partager, les logiciels malveillants, les informations personnelles d'autrui sans leur consentement, le matériel d'abus sexuel sur mineurs ou d'exploitation, et le contenu destiné à harceler, menacer ou nuire à autrui. Conditions complètes : https://tmpfile.link/terms
- **Dropbox** : le seul hébergeur qui utilise votre propre compte. La première fois que vous le choisirez, votre navigateur s'ouvrira pour vous connecter à Dropbox et autoriser l'accès ; ensuite, les téléversements iront directement dans le dossier Apps/CloudUploader NVDA de votre Dropbox et vous recevrez un lien de téléchargement direct permanent. Cloud Uploader ne peut voir que ce dossier d'application, rien d'autre dans votre Dropbox. Les fichiers occupent votre espace Dropbox et toute personne ayant le lien peut télécharger le fichier, alors supprimez-le de Dropbox quand vous ne voulez plus le partager ; vous pouvez le faire depuis le module, dans l'Historique ou juste après le téléversement, avec « Supprimer de Dropbox ». Cela ne fonctionne que pour Dropbox : les autres hébergeurs ne laissent pas Cloud Uploader supprimer votre fichier, alors il reste sur leur serveur jusqu'à son expiration ou jusqu'à ce qu'ils le retirent. Vous pouvez déconnecter Dropbox à tout moment dans les paramètres. Dropbox est entièrement facultatif : vous n'avez pas besoin d'un compte Dropbox, ni de lier quoi que ce soit, pour que Cloud Uploader fonctionne ; les autres hébergeurs ne demandent aucun compte. Vous n'avez pas besoin d'installer ni d'ouvrir l'application Dropbox sur votre ordinateur. CloudUploader communique directement avec Dropbox, et vos fichiers arrivent dans le dossier Apps/CloudUploader NVDA de votre compte. Un téléversement vers Dropbox n'est pas anonyme : le fichier est stocké dans votre propre compte Dropbox. Les places Dropbox peuvent être limitées : pas nécessairement, mais à un moment donné, les nouveaux comptes pourraient ne pas pouvoir se lier jusqu'à ce que davantage de places soient disponibles. Les autres hébergeurs ne sont pas concernés.

**En résumé :** contentez-vous de contenu raisonnable et légal, de tailles de fichiers raisonnables, et ne comptez pas sur ces serveurs pour quoi que ce soit de sensible, de permanent ou de volumineux. Si un serveur bloque votre IP pour une violation des conditions, ce blocage est appliqué par le serveur lui-même — ce module n'a aucun moyen de faire appel ou de le contourner pour vous.

Un court résumé de cet avis est affiché, dans une boîte de dialogue, au premier démarrage de NVDA après l'installation de ce module. Vous devez cocher « J'ai lu et je comprends ce qui précède » avant que Accepter devienne disponible. Choisir Refuser, ou fermer la boîte de dialogue avec Échap, n'enregistre pas l'acceptation, donc elle s'affichera de nouveau au prochain démarrage de NVDA. Elle ne s'affichera plus ensuite, sauf si le texte de cet avis est modifié de façon significative dans une version future — les mises à jour courantes (nouvelles fonctionnalités, corrections de bogues) ne la feront pas réapparaître.

## Réglages

Disponibles sous NVDA+contrôle+g → Cloud Uploader : un serveur par défaut, copie automatique lors du téléversement, taille de l'historique, téléchargements YouTube (la version de yt-dlp, vérifiée en cas de besoin, avec un bouton pour vérifier les mises à jour; une case à cocher pour convertir l'audio YouTube en MP3 ; une case à cocher pour conserver l'audio YouTube téléchargé après le téléversement (activée par défaut : si vous la désactivez, le fichier est supprimé une fois le téléversement réussi, ou si vous annulez ou fermez avant le téléversement) ; sur Windows 7 aussi la version de QuickJS, vérifiée en cas de besoin, avec un bouton pour le configurer), options d'enregistrement (format, qualité, appareil, canaux, démarrage automatique de l'enregistrement, chemin de ffmpeg, avec un bouton pour télécharger ffmpeg), quels éléments apparaissent dans le menu NVDA+alt+o, et un bouton « Afficher le journal de débogage » montrant les lignes récentes du journal de Cloud Uploader — utile pour le dépannage ou le signalement d'un bogue, sans fouiller dans le journal complet de NVDA.

## Remarques

- Un seul téléversement s'exécute à la fois.
- Le téléversement, l'affichage de l'historique et l'enregistrement en arrière-plan sont tous désactivés jusqu'à ce que vous ayez accepté l'avis sur les conditions d'utilisation ci-dessus. Si vous le fermez sans accepter, redémarrez NVDA pour le revoir.
- Tous les raccourcis peuvent être réassignés depuis la boîte de dialogue Gestes de commandes de NVDA (NVDA+N → Préférences → Gestes de commandes → Cloud Uploader).

## Soutien

Si Cloud Uploader vous a été utile, un bouton « Faire un don pour soutenir le développement » est disponible dans les réglages, ou vous pouvez aller directement sur
[ko-fi.com/naday](https://ko-fi.com/naday).

## Contact

Questions, rapports de bogues ou demandes de fonctionnalités : dianarl0206@gmail.com
