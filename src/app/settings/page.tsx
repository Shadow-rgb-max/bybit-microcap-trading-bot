import SettingsForm from "@/components/SettingsForm";
import { PageHeader } from "@/components/ui";
import { getSettings } from "@/lib/queries";

export const dynamic = "force-dynamic";

export default async function SettingsPage() {
  const settings = await getSettings();
  return (
    <div>
      <PageHeader title="Настройки" subtitle="Параметры хранятся в PostgreSQL, бот подхватывает их на каждом цикле без перезапуска." />
      <SettingsForm initial={settings} />
    </div>
  );
}
