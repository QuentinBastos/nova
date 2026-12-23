import type { Viewport } from 'next';
import localFont from 'next/font/local';
import { ThemeProvider } from '@/components/app/theme-provider';
import { Toaster } from '@/components/ui/sonner';
import { cn } from '@/lib/shadcn/utils';
import '@/styles/globals.css';

const commitMono = localFont({
  display: 'swap',
  variable: '--font-commit-mono',
  src: [
    {
      path: '../fonts/CommitMono-400-Regular.otf',
      weight: '400',
      style: 'normal',
    },
    {
      path: '../fonts/CommitMono-700-Regular.otf',
      weight: '700',
      style: 'normal',
    },
    {
      path: '../fonts/CommitMono-400-Italic.otf',
      weight: '400',
      style: 'italic',
    },
    {
      path: '../fonts/CommitMono-700-Italic.otf',
      weight: '700',
      style: 'italic',
    },
  ],
});

// Exporté plutôt qu'écrit dans <head> : Next ajoute sinon sa propre balise viewport après la nôtre,
// sans viewport-fit=cover, et sur iPhone les env(safe-area-inset-*) retombent à 0.
export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
  viewportFit: 'cover',
  themeColor: '#000000',
};

interface RootLayoutProps {
  children: React.ReactNode;
}

export default function RootLayout({ children }: RootLayoutProps) {
  return (
    <html
      lang="fr"
      suppressHydrationWarning
      className={cn(commitMono.variable, 'scroll-smooth font-sans antialiased')}
    >
      <head>
        <title>Nova</title>
        <meta name="description" content="Assistante locale, tickets et todo" />
        <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
        <meta name="mobile-web-app-capable" content="yes" />
        <link rel="apple-touch-icon" href="/icons/apple-touch-icon.png" />
      </head>
      <body className="overflow-x-hidden">
        <ThemeProvider
          attribute="class"
          defaultTheme="dark"
          forcedTheme="dark"
          disableTransitionOnChange
        >
          {/* Avant la page : ses messages du premier chargement (lien vers une conversation supprimée) partaient
              avant que le Toaster les écoute, et se perdaient. En bas : en haut, ils couvraient le titre de la
              vue ; au-dessus de la barre d'onglets, présente jusqu'aux grands écrans (pas seulement sous 600 px).
              Dans le Chat, au-dessus de la saisie : NovaStudio y pose --toast-bottom. */}
          <Toaster
            position="bottom-center"
            offset={{ bottom: 'var(--toast-bottom, 104px)' }}
            mobileOffset={{ bottom: 'var(--toast-bottom, 104px)' }}
          />
          {children}
        </ThemeProvider>
      </body>
    </html>
  );
}
