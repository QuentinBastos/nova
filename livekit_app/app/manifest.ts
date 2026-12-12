import type { MetadataRoute } from 'next';

// Appli installable (ordinateurs et téléphones). Sur ordinateur, « window-controls-overlay » laisse l'appli
// dessiner jusque dans la barre de titre, comme une fenêtre macOS à barre unifiée.
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: 'Nova',
    short_name: 'Nova',
    description: 'Assistante locale, tickets et todo',
    start_url: '/',
    scope: '/',
    display: 'standalone',
    display_override: ['window-controls-overlay', 'standalone'],
    orientation: 'portrait',
    background_color: '#000000',
    theme_color: '#000000',
    lang: 'fr',
    // « Partager » d'Android (lien, texte) : Nova apparaît dans la liste et ouvre /share.
    share_target: {
      action: '/share',
      method: 'GET',
      params: { title: 'title', text: 'text', url: 'url' },
    },
    // Menu de l'icône (clic droit dans le Dock, appui long sur Android). Les mêmes dans l'appli Android
    // (native_app/src-tauri/gen/android/app/src/main/res/xml/shortcuts.xml).
    shortcuts: [
      {
        name: "Aujourd'hui",
        url: '/?view=today',
        icons: [{ src: '/icons/nova-192.png', sizes: '192x192' }],
      },
      {
        // Nouvelle conversation, dictée lancée (NovaStudio.tsx, openFromUrl).
        name: 'Parler à Nova',
        url: '/?new=chat&voice=1',
        icons: [{ src: '/icons/nova-192.png', sizes: '192x192' }],
      },
      {
        name: 'Nouvelle conversation',
        url: '/?new=chat',
        icons: [{ src: '/icons/nova-192.png', sizes: '192x192' }],
      },
      {
        name: 'Tickets',
        url: '/?view=tickets',
        icons: [{ src: '/icons/nova-192.png', sizes: '192x192' }],
      },
      {
        name: 'Todo',
        url: '/?view=todo',
        icons: [{ src: '/icons/nova-192.png', sizes: '192x192' }],
      },
    ],
    icons: [
      { src: '/icons/nova-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
      { src: '/icons/nova-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
      {
        src: '/icons/nova-maskable-512.png',
        sizes: '512x512',
        type: 'image/png',
        purpose: 'maskable',
      },
    ],
  };
}
