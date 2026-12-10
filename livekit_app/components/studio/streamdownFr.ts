// Streamdown (rendu Markdown du chat et des tickets) écrit en anglais les infobulles de ses boutons
// (« Copy Code », « Download table »…) sans option de traduction : on les remplace à la volée. Les
// infobulles servent aussi de nom lu par les lecteurs d'écran (boutons à icône seule).
const FR: Record<string, string> = {
  'Copy Code': 'Copier le code',
  Copy: 'Copier',
  'Copy table': 'Copier le tableau',
  'Copy table as CSV': 'Copier le tableau en CSV',
  'Copy table as TSV': 'Copier le tableau en TSV',
  'Download table': 'Télécharger le tableau',
  'Download table as CSV': 'Télécharger le tableau en CSV',
  'Download table as Markdown': 'Télécharger le tableau en Markdown',
  'Download diagram': 'Télécharger le diagramme',
  'Download diagram as MMD': 'Télécharger le diagramme en MMD',
  'Download diagram as PNG': 'Télécharger le diagramme en PNG',
  'Download diagram as SVG': 'Télécharger le diagramme en SVG',
  'Download file': 'Télécharger le fichier',
  'Download image': 'Télécharger l’image',
  'View fullscreen': 'Plein écran',
  'Exit fullscreen': 'Quitter le plein écran',
  'Zoom in': 'Zoomer',
  'Zoom out': 'Dézoomer',
  'Reset zoom and pan': 'Réinitialiser le zoom',
};

function translate(el: Element) {
  const title = el.getAttribute('title');
  // Lien refusé par le rendu (javascript:, file:…) : « Blocked URL: … » et « [blocked] » en français.
  if (title?.startsWith('Blocked URL: ')) {
    el.setAttribute('title', `Lien bloqué : ${title.slice('Blocked URL: '.length)}`);
    const last = el.lastChild;
    if (last?.nodeType === Node.TEXT_NODE && last.textContent === ' [blocked]') {
      last.textContent = ' [bloqué]';
    }
    return;
  }
  if (title && FR[title]) {
    el.setAttribute('title', FR[title]);
    if (!el.getAttribute('aria-label')) el.setAttribute('aria-label', FR[title]);
  }
}

let installed = false;

/** Une fois par page : traduit les infobulles présentes puis celles qui apparaissent. */
export function installStreamdownFr(): void {
  if (installed || typeof window === 'undefined' || typeof MutationObserver === 'undefined') return;
  installed = true;
  const scan = (root: ParentNode) => root.querySelectorAll('[title]').forEach(translate);
  scan(document);
  new MutationObserver((records) => {
    for (const r of records) {
      if (r.type === 'attributes' && r.target instanceof Element) translate(r.target);
      r.addedNodes.forEach((n) => {
        if (n instanceof Element) {
          translate(n);
          scan(n);
        }
      });
    }
  }).observe(document.body, {
    subtree: true,
    childList: true,
    attributes: true,
    attributeFilter: ['title'],
  });
}
