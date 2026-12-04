import "@/app/styles/external-sources.css";

// Bereichs-CSS «Externe Quellen» (1.12.1 aus tenant-settings.css ausgelagert), nur für diese Route.
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return children;
}
