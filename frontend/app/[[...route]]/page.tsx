import { redirect } from 'next/navigation';
import { PlatformPage } from '@/components/platform/PlatformPage';

/** App Router entry: the shell survives navigation and feature pages own their local form state. */
export default async function Page({ params }: { params: Promise<{ route?: string[] }> }) {
  const { route = [] } = await params;
  if (route[0] === 'group' && route.length === 2) {
    redirect('/');
  }
  return <PlatformPage route={route} />;
}
