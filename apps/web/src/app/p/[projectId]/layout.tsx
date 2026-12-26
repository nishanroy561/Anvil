import { Sidebar } from "@/components/Sidebar";

export default function ProjectLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: { projectId: string };
}) {
  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <Sidebar projectId={params.projectId} />
      <main className="min-w-0 flex-1">{children}</main>
    </div>
  );
}
