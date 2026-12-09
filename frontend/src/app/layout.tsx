import type { Metadata, Viewport } from "next";
import { Inter, Geist_Mono } from "next/font/google";
import "./globals.css";

const geistSans = Inter({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "PermiPath — French Residence Permits & Work Authorisation",
  description:
    "Official-source answers on French residence permits and work authorisations, cited at article level.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  // Let the layout viewport resize when the on-screen keyboard opens, so a
  // dvh-sized app shell shrinks with it and the composer stays above the keys.
  interactiveWidget: "resizes-content",
};

const THEME_INIT_SCRIPT = `(function(){try{var s=localStorage.getItem('permipath-theme');var d=s==='dark'||(s!=='light'&&window.matchMedia('(prefers-color-scheme: dark)').matches);if(d){document.documentElement.classList.add('dark');}else{document.documentElement.classList.remove('dark');}}catch(e){}})();`;

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="fr"
      suppressHydrationWarning
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body className="min-h-full flex flex-col bg-background text-foreground transition-colors duration-200">
        {children}
      </body>
    </html>
  );
}
