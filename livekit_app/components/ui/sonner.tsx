'use client';

import { useTheme } from 'next-themes';
import {
  CircleCheckIcon,
  InfoIcon,
  Loader2Icon,
  OctagonXIcon,
  TriangleAlertIcon,
} from 'lucide-react';
import { Toaster as Sonner, type ToasterProps } from 'sonner';

const Toaster = ({ ...props }: ToasterProps) => {
  const { theme = 'system' } = useTheme();

  return (
    <Sonner
      theme={theme as ToasterProps['theme']}
      className="toaster group"
      icons={{
        success: <CircleCheckIcon className="size-4" />,
        info: <InfoIcon className="size-4" />,
        warning: <TriangleAlertIcon className="size-4" />,
        error: <OctagonXIcon className="size-4" />,
        loading: <Loader2Icon className="size-4 animate-spin" />,
      }}
      style={
        {
          '--normal-bg': 'rgb(36 36 44 / 0.78)',
          '--normal-text': 'rgb(255 255 255 / 0.94)',
          '--normal-border': 'rgb(255 255 255 / 0.12)',
          '--border-radius': '18px',
        } as React.CSSProperties
      }
      mobileOffset={{ top: 'calc(env(safe-area-inset-top) + 8px)' }}
      toastOptions={{
        className: 'backdrop-blur-2xl backdrop-saturate-200 shadow-2xl',
      }}
      {...props}
    />
  );
};

export { Toaster };
