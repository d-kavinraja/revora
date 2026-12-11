import { notFound } from 'next/navigation';

import { DocsArticle } from '@/components/docs/docs-article';
import { DOC_BY_SLUG, DOC_ORDER } from '@/lib/docs-content';

/** Every documentation page is known at build time. */
export function generateStaticParams() {
  // `intro` is served by /docs itself; the rest get /docs/<slug>.
  return DOC_ORDER.filter((slug) => slug !== 'intro').map((slug) => ({ slug }));
}

export default async function DocPage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  const doc = DOC_BY_SLUG[slug];
  if (!doc || slug === 'intro') notFound();
  return <DocsArticle doc={doc} />;
}
