import { LeadsList } from "@/features/leads/LeadsList";

export default async function LeadsPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const { status } = await searchParams;
  const initialStatus = typeof status === "string" ? status : "";
  return <LeadsList key={initialStatus} initialStatus={initialStatus} />;
}
