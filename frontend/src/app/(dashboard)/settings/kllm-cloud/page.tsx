'use client';

import { useEffect } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { CloudLightning } from 'lucide-react';

import { useAuthStore } from '@/store/useAuthStore';
import { PageHeader } from '@/components/shared/page-header';
import { LoaderIcon } from '@/components/ui/loader-icon';
import { control } from '@/lib/control-styles';

/**
 * kLLM Cloud moved into the admin console.
 *
 * The hosted kLLM Cloud fleet is operated centrally — its configuration is an
 * admin responsibility, not a user setting — so this user-facing route no
 * longer renders a configuration page. Admins are sent to the console; every
 * other account lands on the kLLM runtime settings it can actually change.
 */
export default function KllmCloudMovedPage() {
  const router = useRouter();
  const user = useAuthStore((state) => state.user);
  const isAdmin = user?.role === 'admin';
  const destination = isAdmin ? '/admin/kllm-cloud' : '/settings/kllm';

  useEffect(() => {
    router.replace(destination);
  }, [destination, router]);

  return (
    <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8">
      <PageHeader
        title="kLLM Cloud is managed in the admin console"
        support="Hosted kLLM Cloud models are configured centrally. Your account keeps access to the approved models it can use."
      />
      <div
        role="status"
        aria-live="polite"
        className="flex max-w-[640px] flex-col gap-4 rounded-xl border border-border bg-surface-1 p-5"
      >
        <span className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-border bg-surface-2 text-muted-foreground">
          <CloudLightning size={16} aria-hidden="true" />
        </span>
        <p className="flex items-center gap-2 text-sm text-foreground">
          <LoaderIcon size={13} animate />
          Moving you to {isAdmin ? 'the admin kLLM Cloud console' : 'kLLM runtime settings'}…
        </p>
        <p className="text-xs leading-relaxed text-muted-foreground">
          {isAdmin
            ? 'Use the console to manage endpoints, approved models and fleet health.'
            : 'Configure your local kLLM runtime, or review the providers and API keys your account uses.'}
        </p>
        <div className="flex flex-wrap gap-2">
          <Link href={destination} className={control('primary', 'sm')}>
            Continue to {isAdmin ? 'admin console' : 'kLLM settings'}
          </Link>
          <Link href="/settings/providers" className={control('outline', 'sm')}>
            Providers
          </Link>
        </div>
      </div>
    </div>
  );
}
