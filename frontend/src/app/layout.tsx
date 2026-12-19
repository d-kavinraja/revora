import type { Metadata, Viewport } from "next";
import { Oxanium, Inter, Inter_Tight, JetBrains_Mono } from "next/font/google";
import "./globals.css";

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-jetbrains-mono",
  display: "swap",
  weight: ["400", "500", "600", "700"],
});
import { Providers } from "./providers";
import { GlobalAnnouncementBanner } from "@/components/shared/global-announcement-banner";
import { REVORA, getSiteUrl, isIndexableDeployment } from "@/lib/site";
import { buildStructuredData } from "@/lib/structured-data";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});

// Display face for the bloom landing page (400/500/600/700 + italic 400/500).
const interTight = Inter_Tight({
  subsets: ["latin"],
  variable: "--font-inter-tight",
  display: "swap",
  weight: ["400", "500", "600", "700"],
  style: ["normal", "italic"],
});

const oxanium = Oxanium({
  subsets: ["latin"],
  variable: "--font-oxanium",
  display: "swap",
});

const siteTitle = `${REVORA.systemName} | ${REVORA.tagline}`;
const googleSiteVerification = process.env.GOOGLE_SITE_VERIFICATION?.trim();

/**
 * Global metadata.
 *
 * `metadataBase` points at the canonical production origin (never at a preview
 * deployment), so relative URLs such as the sitemap entries resolve correctly.
 * The canonical URL itself is intentionally NOT set here: each page declares its own
 * (`/` in the marketing route group), so no page can be accidentally canonicalised to
 * the homepage.
 */
export const metadata: Metadata = {
  metadataBase: new URL(getSiteUrl()),
  applicationName: REVORA.name,
  title: {
    default: siteTitle,
    template: `%s | ${REVORA.name}`,
  },
  description: REVORA.description,
  authors: [{ name: "Revora Team", url: REVORA.github.repo }],
  creator: "Revora Team",
  publisher: REVORA.name,
  category: "technology",
  openGraph: {
    type: "website",
    siteName: REVORA.systemName,
    title: siteTitle,
    description: REVORA.description,
    locale: "en_US",
  },
  twitter: {
    card: "summary_large_image",
    title: siteTitle,
    description: REVORA.description,
  },
  robots: isIndexableDeployment()
    ? {
        index: true,
        follow: true,
        googleBot: {
          index: true,
          follow: true,
          "max-image-preview": "large",
          "max-snippet": -1,
          "max-video-preview": -1,
        },
      }
    : {
        // Preview deployments stay out of the index entirely.
        index: false,
        follow: false,
      },
  ...(googleSiteVerification ? { verification: { google: googleSiteVerification } } : {}),
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  colorScheme: "light dark",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f4f6fb" },
    { media: "(prefers-color-scheme: dark)", color: "#0a1020" },
  ],
};

// Runs synchronously at the top of <body>, before first paint. It mirrors ThemeProvider's
// resolution (stored Zustand value, else the OS preference, else dark; /admin uses its
// own key) so the theme class is on <html> from the first frame instead of after
// rehydration. It also keeps <meta name="theme-color"> in step with the resolved theme.
const THEME_BOOT_SCRIPT = `(function () {
  var isAdmin = location.pathname.indexOf("/admin") === 0 ||
    location.pathname.indexOf("/setup") === 0;
  var prefersLight = false;
  try { prefersLight = window.matchMedia("(prefers-color-scheme: light)").matches; } catch (e) {}
  var theme = prefersLight ? "light" : "dark";
  try {
    var raw = localStorage.getItem(isAdmin ? "revora-admin-theme" : "revora-theme");
    if (raw) {
      var parsed = raw;
      try { parsed = JSON.parse(raw); } catch (e) {}
      var value = parsed && parsed.state ? parsed.state.theme : parsed;
      if (value === "light" || value === "dark") theme = value;
    }
  } catch (e) {}
  var root = document.documentElement;
  root.classList.add(isAdmin ? "admin-" + theme : theme);
  root.style.colorScheme = theme;
  var isDocs = location.pathname.indexOf("/docs") === 0;
  var colors = isDocs
    ? { light: "#f4f6fb", dark: "#0a1020" }
    : { light: "#ffffff", dark: "#0b0b12" };
  var metas = document.querySelectorAll('meta[name="theme-color"]');
  for (var i = 0; i < metas.length; i++) {
    var media = metas[i].getAttribute("media") || "";
    if (media.indexOf("dark") !== -1) metas[i].setAttribute("content", colors.dark);
    else metas[i].setAttribute("content", colors.light);
  }
})();`;

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className={`${inter.variable} ${interTight.variable} ${oxanium.variable} ${jetbrainsMono.variable} min-h-screen bg-background text-foreground antialiased font-sans`}>
        {/* Keep this in <body>, not the head: React hydrates it in place, so it
            is never recreated as an inert client script on refresh. */}
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOT_SCRIPT }} />
        <Providers>
          <GlobalAnnouncementBanner />
          {children}
        </Providers>
        <script
          type="application/ld+json"
          dangerouslySetInnerHTML={{ __html: JSON.stringify(buildStructuredData()) }}
        />
        {/*
          Dev-only design-helper script. It must never reach a production build: besides
          being useless there, it exposes a local helper endpoint and token in the HTML.
        */}
        {process.env.NODE_ENV === "development" && (
          <>
                      </>
        )}

</body>
    </html>
  );
}
