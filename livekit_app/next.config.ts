import type { NextConfig } from 'next';

const nextConfig: NextConfig = {
  // Pas de gzip : il met en tampon les flux SSE (/api/events, /api/chat), et le Studio ne recevait
  // ni le statut des interrupteurs ni les demandes de validation.
  compress: false,
  images: {
    unoptimized: true,
  },
  async rewrites() {
    return [
      {
        source: '/backend/:path*',
        destination: 'http://127.0.0.1:8420/:path*',
      },
    ];
  },
};

export default nextConfig;
