import { SecurityBlocks } from "@/components/admin/security/security-blocks";
import { adminCanServer } from "@/lib/admin/tenant-detail-server";

export default async function AdminSecurityBlocksPage() {
  const allowed = await adminCanServer("security.blocks.manage");
  return (
    <section className="panel section-stack admin-security-panel">
      <SecurityBlocks canWrite={allowed} />
    </section>
  );
}
