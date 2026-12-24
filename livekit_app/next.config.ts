import type { NextConfig } from 'next';

const nextConfig: NextConfig = {
  // Build à part pour les tests de bout en bout (e2e/) : jamais à la place de celui que sert le vrai Studio.
  distDir: process.env.NOVA_DIST_DIR || '.next',
  // Le middleware (middleware.ts) passe par une copie du corps des requêtes, limitée à 10 Mo par défaut : un
  // fichier joint à un ticket (200 Mo au plus) ou partagé depuis le téléphone (50 Mo, backend/sharing.py) était
  // tronqué en route.
  experimental: {
    // Créer ou fusionner une copie de travail attend git et les vérifications du projet (hooks), sans rien envoyer d'ici là.
    proxyTimeout: 300_000,
    middlewareClientMaxBodySize: '210mb',
  },
  // Pas de gzip : il met en tampon les flux SSE (/api/events, /api/chat), et le Studio ne recevait
  // ni le statut des interrupteurs ni les demandes de validation.
  compress: false,
  images: {
    unoptimized: true,
  },
  // Filet sous le rendu Markdown (components/studio/safeMarkdown.ts) : le navigateur ne charge
  // d'office aucune image, média, feuille de style ni police d'un autre hôte, sauf les captures
  // des tickets GitHub et les pochettes de Spotify (CDN de Spotify, que personne d'autre ne remplit). Une
  // image glissée dans une réponse par un texte piégé ne peut donc rien envoyer au dehors.
  async headers() {
    return [
      {
        source: '/:path*',
        headers: [
          {
            key: 'Content-Security-Policy',
            value: [
              // Pochettes de la vue Musique (Spotify : i.scdn.co, mosaic.scdn.co, *.spotifycdn.com).
              "img-src 'self' data: blob: https://github.com https://*.githubusercontent.com https://*.scdn.co https://*.spotifycdn.com",
              "media-src 'self' data: blob:",
              // Styles en ligne posés par Next et les composants ; polices de l'appli (KaTeX et
              // Commit Mono sont servies par /_next). Un @import ou @font-face d'un autre hôte
              // glissé dans une réponse ne part donc pas.
              "style-src 'self' 'unsafe-inline'",
              "font-src 'self' data:",
              // Jamais dans un cadre d'une autre page (clic piégé sur « Valider ») : Nova Studio et Nova.app
              // ouvrent le Studio comme page principale, pas dans un cadre.
              "frame-ancestors 'none'",
              // Ni plugin, ni <base> qui détournerait les adresses relatives, ni formulaire envoyé ailleurs.
              "object-src 'none'",
              "base-uri 'self'",
              "form-action 'self'",
            ].join('; '),
          },
          { key: 'X-Frame-Options', value: 'DENY' },
          // Un lien ouvert depuis une réponse ou une note ne dit pas au site visité l'adresse de Nova (nom de la
          // machine et du tailnet).
          { key: 'Referrer-Policy', value: 'no-referrer' },
          { key: 'X-Content-Type-Options', value: 'nosniff' },
        ],
      },
    ];
  },
  async rewrites() {
    return [
      {
        source: '/backend/:path*',
        // NOVA_BACKEND_URL (lu au build) : tests de bout en bout (e2e/), qui lancent un backend jetable sur un
        // autre port pour ne jamais toucher le vrai.
        destination: `${process.env.NOVA_BACKEND_URL ?? 'http://127.0.0.1:8420'}/:path*`,
      },
    ];
  },
};

export default nextConfig;
