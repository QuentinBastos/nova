import { type NextRequest, NextResponse } from 'next/server';

// Toute requête du Studio vers le backend (/backend/*) passe par ici avant le proxy de next.config.ts.
// Le backend y reconnaît une requête de navigateur relayée par l'interface (jamais un client natif de la
// machine maison) et apprend sur quelle adresse l'interface écoute (NOVA_UI_HOST, posé par le service) :
// seul un Studio qui n'écoute que sur 127.0.0.1 peut appairer sans code le navigateur de la machine maison.
//
// Le filtre couvre TOUTES les adresses : les réécritures de Next ignorent la casse (/BACKEND/… est aussi
// relayé au backend), alors qu'un filtre « /backend/:path* » la respecte et laisserait passer ces requêtes
// sans marque.
export function middleware(request: NextRequest) {
  if (!request.nextUrl.pathname.toLowerCase().startsWith('/backend')) return NextResponse.next();
  const headers = new Headers(request.headers);
  headers.set('x-nova-ui', '1');
  headers.set('x-nova-ui-bind', process.env.NOVA_UI_HOST ?? '');
  return NextResponse.next({ request: { headers } });
}

export const config = { matcher: '/:path*' };
