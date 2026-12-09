'use client';

import { useEffect, useRef, useState } from 'react';
import { ApiKey, ModelMetadata, Repository } from '@/lib/api';
import { XIcon } from '@animateicons/react/lucide';
import { AlertTriangle, Lock, Star } from 'lucide-react';
import { ProviderIcon } from '@/components/ui/provider-icon';
import { providerDisplayName } from '@/components/ui/provider-brand';
import { ManagedByRevora } from '@/components/shared/managed-by-revora';
import { useToast } from '@/components/ui/toaster';
import { usePlatformFeatures, featureState } from '@/lib/use-platform-features';

type IconHandle = { startAnimation: () => void; stopAnimation: () => void };

export type RepositoryConfig = {
  assigned_provider?: string;
  assigned_model?: string;
  assigned_key_id?: string;
  reviews_enabled?: boolean;
  fallback_enabled?: boolean;
};

/** The shared repository model-mapping dialog used by every repository surface. */
export function ConfigModal({
  repo,
  availableModels,
  apiKeys,
  managedProviders,
  onClose,
  onSave,
}: {
  repo: Repository;
  availableModels: Record<string, ModelMetadata[]>;
  apiKeys: ApiKey[];
  managedProviders: string[];
  onClose: () => void;
  onSave: (config: RepositoryConfig) => Promise<void>;
}) {
  const providers = Object.keys(availableModels);
  const dialogRef = useRef<HTMLDivElement>(null);

  const [selectedProvider, setSelectedProvider] = useState(() => {
    const saved = repo.settings?.assigned_provider;
    return (saved && providers.includes(saved)) ? saved : (providers[0] ?? '');
  });

  const matchProvider = (p1: string, p2: string) => {
    const norm1 = (p1 || '').toLowerCase().replace('_nim', '');
    const norm2 = (p2 || '').toLowerCase().replace('_nim', '');
    return norm1 === norm2;
  };

  // Managed providers (kLLM, kLLM Cloud) are server-owned: no user key exists,
  // and the catalogue only contains models the provider reports as ready.
  const isManagedProvider =
    selectedProvider === 'kllm' ||
    selectedProvider === 'kllm-cloud' ||
    managedProviders.some((p) => matchProvider(p, selectedProvider));

  const providerKeys = apiKeys.filter(k => matchProvider(k.provider, selectedProvider) && k.is_valid && (k.is_enabled !== false));

  const [selectedKeyId, setSelectedKeyId] = useState(() => {
    const saved = repo.settings?.assigned_key_id;
    return (saved && providerKeys.some(k => k.id === saved)) ? saved : (providerKeys[0]?.id ?? '');
  });

  const allModels = availableModels[selectedProvider] || availableModels[selectedProvider === 'nvidia' ? 'nvidia_nim' : 'nvidia'] || [];

  const [showDeprecated, setShowDeprecated] = useState(false);
  const [showPreview, setShowPreview] = useState(false);
  const [showUnavailable, setShowUnavailable] = useState(false);

  const models = allModels.filter((m) => {
    if (!showUnavailable && !m.accessible) return false;
    if (!showDeprecated && m.deprecated) return false;
    if (!showPreview && (m.preview || m.experimental)) return false;
    return true;
  });

  const [selectedModel, setSelectedModel] = useState(() => {
    const saved = repo.settings?.assigned_model;
    if (saved && models.some(m => m.model_name === saved)) return saved;
    return models.find(m => m.accessible)?.model_name || '';
  });

  const [reviewsEnabled, setReviewsEnabled] = useState(repo.reviews_enabled);
  const [fallbackEnabled, setFallbackEnabled] = useState(
    Boolean(repo.settings?.fallback_enabled ?? repo.fallback_enabled ?? false),
  );
  const [saving, setSaving] = useState(false);
  const settingsRef = useRef<IconHandle>(null);
  const { toast } = useToast();

  // Saving repository routing config is flag-gated server-side (§11.1).
  // The modal still shows the current mapping; only the save is blocked.
  const { data: features } = usePlatformFeatures();
  const routingFlag = featureState(features, 'routing_mapping');
  const routingEnabled = routingFlag.status === 'enabled';

  // The selected key follows the chosen provider. Adjusted during render
  // (the documented "derive state instead of syncing with an effect" pattern,
  // same as TextFilter) so no setState happens inside an effect.
  const validKeys = apiKeys.filter(k => matchProvider(k.provider, selectedProvider) && k.is_valid && (k.is_enabled !== false));
  if (validKeys.length > 0 && !validKeys.some(k => k.id === selectedKeyId)) {
    setSelectedKeyId(validKeys[0].id);
  } else if (validKeys.length === 0 && selectedKeyId !== '') {
    setSelectedKeyId('');
  }

  // Same render-time adjustment for the model chosen for the provider.
  if (selectedProvider && models.length > 0 && !models.some(m => m.model_name === selectedModel)) {
    const firstAccessible = models.find(m => m.accessible);
    if (firstAccessible) {
      setSelectedModel(firstAccessible.model_name);
    }
  }

  useEffect(() => {
    settingsRef.current?.startAnimation?.();
  }, []);

  // Trap focus & handle escape
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handleKeyDown);
    dialogRef.current?.focus();
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [onClose]);

  const handleSave = async () => {
    if (!routingEnabled) return;
    setSaving(true);
    try {
      await onSave({
        assigned_provider: selectedProvider || undefined,
        assigned_model: selectedModel || undefined,
        // A managed provider is server-owned; never send a key id.
        assigned_key_id: isManagedProvider ? undefined : (selectedKeyId || undefined),
        reviews_enabled: reviewsEnabled,
        fallback_enabled: fallbackEnabled,
      });
      onClose(); // Only close on success
    } catch (err) {
      const { response, message } = err as {
        response?: { data?: { detail?: string } };
        message?: string;
      };
      toast({
        title: 'Failed to save configuration',
        description: response?.data?.detail || message,
        type: 'error',
      });
    } finally {
      setSaving(false);
    }
  };

  const isReviewActive = repo.active_review_status === 'queued' || repo.active_review_status === 'pending' || repo.active_review_status === 'running';

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-background/80 backdrop-blur-sm" onClick={onClose}>
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="modal-title"
        tabIndex={-1}
        className="w-full max-w-md bg-surface-1 border border-border rounded-xl shadow-2xl p-6 outline-none max-h-[90vh] overflow-y-auto"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-5">
          <div className="flex items-center gap-3">
            {selectedProvider && (
              <div className="w-10 h-10 rounded-xl bg-surface-2 border border-border flex items-center justify-center shrink-0">
                <ProviderIcon slug={selectedProvider} size={20} />
              </div>
            )}
            <div>
              <h3 id="modal-title" className="text-lg font-semibold text-foreground flex items-center gap-2">
                Configure Model
              </h3>
              <p className="text-xs text-muted-foreground mt-0.5">{repo.full_name}</p>
            </div>
          </div>
          <button onClick={onClose} className="p-1 rounded text-muted-foreground hover:text-foreground transition-colors cursor-pointer" aria-label="Close dialog">
            <XIcon size={18} />
          </button>
        </div>

        {isReviewActive && (
          <div className="mb-4 p-3 rounded-lg bg-amber-500/15 border border-amber-500/30 flex items-start gap-2.5 text-xs text-amber-400 leading-relaxed">
            <Lock size={16} className="shrink-0 mt-0.5 text-amber-400" />
            <div>
              <strong>Configuration Locked:</strong> A Pull Request review is currently <strong>{repo.active_review_status}</strong> on this repository. Model settings cannot be changed until the review completes.
            </div>
          </div>
        )}

        {providers.length === 0 ? (
          <div className="text-center py-6">
            <p className="text-sm text-muted-foreground">No API keys configured.</p>
            <p className="text-xs text-muted-foreground mt-1">Add an API key in Settings to enable model selection.</p>
          </div>
        ) : (
          <div className="space-y-4">
            {/* Provider Selector */}
            <div>
              <label htmlFor="provider-select" className="text-xs font-medium text-muted-foreground">Provider</label>
              <div className="relative flex items-center mt-1.5">
                <div className="absolute left-3 pointer-events-none flex items-center justify-center">
                  <ProviderIcon slug={selectedProvider} size={16} />
                </div>
                <select
                  id="provider-select"
                  value={selectedProvider}
                  disabled={isReviewActive}
                  onChange={(e) => setSelectedProvider(e.target.value)}
                  className="w-full pl-9 pr-3 py-2 bg-surface-2 border border-border rounded-lg text-sm text-foreground focus:outline-none focus:border-brand/50 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {providers.map((p) => {
                    const labelName = (p === 'nvidia' || p === 'nvidia_nim') ? 'NVIDIA NIM' : providerDisplayName(p);
                    return (
                      <option key={p} value={p}>{labelName}</option>
                    );
                  })}
                </select>
              </div>
            </div>

            {/* API Key Selector */}
            {isManagedProvider ? (
              <div className="p-3 rounded-lg bg-brand/10 border border-brand/20 text-xs text-foreground/80 leading-relaxed">
                <span className="inline-flex flex-wrap items-center gap-1.5">
                  <strong className="text-foreground">
                    {selectedProvider === 'kllm' ? 'kLLM' : 'kLLM Cloud'}
                  </strong>
                  <ManagedByRevora size="xs" className="shrink-0" />
                </span>{' '}
                Revora manages this model through the Revora platform. No API key
                is required and none is stored for your account.
              </div>
            ) : providerKeys.length > 0 ? (
              <div>
                <label htmlFor="key-select" className="text-xs font-medium text-muted-foreground">API key</label>
                <select
                  id="key-select"
                  value={selectedKeyId}
                  disabled={isReviewActive}
                  onChange={(e) => setSelectedKeyId(e.target.value)}
                  className="w-full mt-1.5 px-3 py-2 bg-surface-2 border border-border rounded-lg text-sm text-foreground focus:outline-none focus:border-brand/50 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {providerKeys.map((k) => (
                    <option key={k.id} value={k.id}>
                      {k.label} ({k.masked_key})
                    </option>
                  ))}
                </select>
              </div>
            ) : (
              <div className="p-3 rounded-lg bg-amber-500/10 border border-amber-500/20 text-xs text-amber-500">
                No active API key found for this provider. Configure an API key in Settings &gt; API Keys to enable reviews.
              </div>
            )}

            {/* Model Selector */}
            <div>
              <div className="flex items-center justify-between mb-1.5">
                <label htmlFor="model-select" className="text-xs font-medium text-muted-foreground">Model</label>
                {isManagedProvider ? (
                  <span className="text-[11px] text-muted-foreground">Loaded models only</span>
                ) : (
                  <div className="flex gap-2">
                    <label className="flex items-center gap-1 cursor-pointer text-[11px] text-muted-foreground">
                      <input type="checkbox" checked={showPreview} disabled={isReviewActive} onChange={(e) => setShowPreview(e.target.checked)} className="accent-brand rounded-sm" /> Preview
                    </label>
                    <label className="flex items-center gap-1 cursor-pointer text-[11px] text-muted-foreground">
                      <input type="checkbox" checked={showDeprecated} disabled={isReviewActive} onChange={(e) => setShowDeprecated(e.target.checked)} className="accent-brand rounded-sm" /> Deprecated
                    </label>
                    <label className="flex items-center gap-1 cursor-pointer text-[11px] text-muted-foreground">
                      <input type="checkbox" checked={showUnavailable} disabled={isReviewActive} onChange={(e) => setShowUnavailable(e.target.checked)} className="accent-brand rounded-sm" /> Unavailable
                    </label>
                  </div>
                )}
              </div>
              <div className="relative flex items-center">
                <div className="absolute left-3 pointer-events-none flex items-center justify-center">
                  <ProviderIcon slug={selectedProvider} size={16} />
                </div>
                <select
                  id="model-select"
                  value={selectedModel}
                  disabled={isReviewActive}
                  onChange={(e) => setSelectedModel(e.target.value)}
                  className="w-full pl-9 pr-3 py-2 bg-surface-2 border border-border rounded-lg text-sm text-foreground focus:outline-none focus:border-brand/50 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {models.map((m, idx) => {
                    let badge = '';
                    if (m.admin_disabled) badge = ' [Disabled]';
                    else if (!m.accessible) badge = ' [Unavailable]';
                    else if (m.loads_on_demand) badge = ' [Loads on demand]';
                    else if (idx < 5) badge = ' [Recommended]';
                    else if (m.deprecated) badge = ' [Deprecated]';
                    else if (m.preview || m.experimental) badge = ' [Preview]';
                    else if (m.enterprise_only) badge = ' [Enterprise]';
                    else badge = ' [High Load Server]';

                    return (
                      <option key={m.model_name} value={m.model_name} disabled={!m.accessible || !!m.admin_disabled} title={m.admin_disabled ? 'Temporarily disabled by admin.' : (!m.accessible ? 'This model is inaccessible with your current API key permissions.' : '')}>
                        {m.model_name}{badge}
                      </option>
                    );
                  })}
                </select>
              </div>

              {isManagedProvider && models.length === 0 && (
                <div className="mt-2.5 p-2.5 rounded-lg bg-amber-500/10 border border-amber-500/20 text-xs text-amber-500 leading-relaxed">
                  No {selectedProvider === 'kllm-cloud' ? 'kLLM Cloud' : 'kLLM'} models are available right now. An administrator can
                  load one or approve it for on-demand loading from the admin
                  console. The existing mapping is kept until you change it.
                </div>
              )}

              {/* Dynamic Model Status Banner */}
              {selectedModel && (!isReviewActive) && (() => {
                const selectedIdx = models.findIndex(m => m.model_name === selectedModel);
                if (selectedIdx >= 0 && selectedIdx < 5) {
                  return (
                    <div className="mt-2.5 p-2.5 rounded-lg bg-emerald-500/10 border border-emerald-500/20 flex items-center gap-2 text-xs text-emerald-400">
                      <Star size={14} className="shrink-0 text-amber-400 fill-amber-400" />
                      <span><strong>Recommended Model:</strong> High throughput, optimized for fast code reviews with low latency.</span>
                    </div>
                  );
                } else if (selectedIdx >= 5) {
                  return (
                    <div className="mt-2.5 p-2.5 rounded-lg bg-amber-500/10 border border-amber-500/20 flex items-start gap-2 text-xs text-amber-400 leading-relaxed">
                      <AlertTriangle size={16} className="shrink-0 mt-0.5 text-amber-400" />
                      <div>
                        <strong>High Load Notice:</strong> Non-recommended models on open public API servers may experience server queue load, higher response latency, or timeouts. For fast reviews, select a Recommended model.
                      </div>
                    </div>
                  );
                }
                return null;
              })()}
            </div>

            {/* Reviews Toggle */}
            <div className="flex items-center justify-between py-2">
              <div>
                <label id="reviews-label" className="text-sm font-medium text-foreground">Reviews Enabled</label>
                <p className="text-xs text-muted-foreground">Automatically review pull requests</p>
              </div>
              <button
                role="switch"
                disabled={isReviewActive}
                aria-checked={reviewsEnabled}
                aria-labelledby="reviews-label"
                onClick={() => !isReviewActive && setReviewsEnabled(!reviewsEnabled)}
                className={`relative w-10 h-5 rounded-full transition-colors ${isReviewActive ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'} ${reviewsEnabled ? 'bg-brand' : 'bg-muted'}`}
              >
                <div className={`absolute top-0.5 w-4 h-4 rounded-full bg-surface-1 shadow transition-transform ${reviewsEnabled ? 'left-5.5 translate-x-0' : 'left-0.5'}`} />
              </button>
            </div>

            {/* Fallback Toggle */}
            <div className="flex items-start justify-between py-2 gap-3">
              <div className="min-w-0">
                <label id="fallback-label" className="text-sm font-medium text-foreground">Allow automatic fallback</label>
                <p className="text-xs text-muted-foreground">
                  When the mapped model is unavailable or fails, Revora may use your
                  configured routing preferences to pick an eligible alternative.
                  Disabling means the mapped model must be available for the review.
                </p>
              </div>
              <button
                role="switch"
                disabled={isReviewActive}
                aria-checked={fallbackEnabled}
                aria-labelledby="fallback-label"
                onClick={() => !isReviewActive && setFallbackEnabled(!fallbackEnabled)}
                className={`relative w-10 h-5 rounded-full transition-colors shrink-0 ${isReviewActive ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'} ${fallbackEnabled ? 'bg-brand' : 'bg-muted'}`}
              >
                <div className={`absolute top-0.5 w-4 h-4 rounded-full bg-surface-1 shadow transition-transform ${fallbackEnabled ? 'left-5.5 translate-x-0' : 'left-0.5'}`} />
              </button>
            </div>

            {/* Save Button */}
            {!routingEnabled && (
              <div
                role="status"
                className="rounded-lg border border-border bg-surface-2 p-3 text-xs text-muted-foreground"
              >
                {routingFlag.message ||
                  'Changing routing configuration is temporarily unavailable.'}
              </div>
            )}
            <button
              onClick={handleSave}
              disabled={saving || !selectedModel || isReviewActive || !routingEnabled}
              title={!routingEnabled ? routingFlag.message ?? undefined : undefined}
              className="w-full py-2.5 bg-brand hover:bg-brand-hover disabled:opacity-50 text-brand-foreground rounded-lg text-sm font-semibold transition-colors cursor-pointer disabled:cursor-not-allowed"
            >
              {isReviewActive ? (
                <span className="inline-flex items-center gap-2">
                  <Lock size={14} />
                  Configuration Locked (Review Active)
                </span>
              ) : saving ? 'Saving...' : 'Save Configuration'}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
