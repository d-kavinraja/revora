'use client';

import { useEffect, useState, useRef } from 'react';
import { api, ApiKey, ApiKeyHealth, Provider } from '@/lib/api';
import { pollOperation } from '@/lib/use-operation-job';
import {
  KeyIcon,
  TrashIcon,
  PlusIcon,
  LoaderCircleIcon,
  CircleCheckIcon,
  TriangleAlertIcon,
} from '@animateicons/react/lucide';
import { LoaderIcon } from '@/components/ui/loader-icon';
import { useToast } from '@/components/ui/toaster';
import { ProviderIcon } from '@/components/ui/provider-icon';
import { FeatureUnavailable } from '@/components/shared/feature-unavailable';
import { usePlatformFeatures, featureState, isFeatureEnabled } from '@/lib/use-platform-features';
import { PageHeader } from '@/components/shared/page-header';
import { SettingsShell } from '@/components/shared/settings-shell';

type IconHandle = { startAnimation: () => void; stopAnimation: () => void };

export default function ApiKeysSettingsPage() {
  const [keys, setKeys] = useState<ApiKey[]>([]);
  const [loading, setLoading] = useState(true);
  const [providers, setProviders] = useState<Provider[]>([]);
  const { toast } = useToast();

  // Key addition (create/update/rotate) is flag-gated server-side; reads,
  // tests, and deletes stay available. Hide add affordances when disabled.
  const { data: features } = usePlatformFeatures();
  const addKeys = featureState(features, 'api_keys_add');
  const addEnabled = addKeys.status === 'enabled';
  const customEndpointsEnabled = isFeatureEnabled(features, 'openai_compatible');

  // Form State
  const [showAddForm, setShowAddForm] = useState(false);
  const [editingKeyId, setEditingKeyId] = useState<string | null>(null);
  const [provider, setProvider] = useState('openai');
  const [label, setLabel] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [modelHints, setModelHints] = useState('');
  const [formErrors, setFormErrors] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState(false);

  // Test Key State
  const [testingKeyId, setTestingKeyId] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<Record<string, { status: string; message: string; error_type?: string | null }>>({});

  // Delete confirm state
  const [deleteConfirmId, setDeleteConfirmId] = useState<string | null>(null);

  // Health state
  const [healthKeyId, setHealthKeyId] = useState<string | null>(null);
  const [healthData, setHealthData] = useState<Record<string, ApiKeyHealth[]>>({});

  // Validate all state
  const [validatingAll, setValidatingAll] = useState(false);
  const [validationProgress, setValidationProgress] = useState<{ current: number; total: number } | null>(null);
  const [batchJobId, setBatchJobId] = useState<string | null>(null);

  const trashIconRefs = useRef<Record<string, IconHandle | null>>({});
  const refreshIconRefs = useRef<Record<string, IconHandle | null>>({});
  const plusIconRef = useRef<IconHandle>(null);

  useEffect(() => {
    async function loadData() {
      try {
        const [keysData, , providersData, recentOps] = await Promise.all([
          api.getApiKeys(),
          api.getThemeConfig(),
          api.getProviders(),
          api.listOperations({ limit: 20 }),
        ]);
        setKeys(keysData);
        setProviders(providersData);
        const usable = providersData.find(
          (p) => p.is_enabled && p.status === 'available' && p.allow_key_addition,
        );
        if (usable) {
          setProvider((prev) =>
            providersData.some(
              (p) =>
                p.slug === prev &&
                p.is_enabled &&
                p.status === 'available' &&
                p.allow_key_addition,
            )
              ? prev
              : usable.slug,
          );
        }

        const hydrated: Record<string, { status: string; message: string; error_type?: string | null }> = {};
        for (const job of recentOps) {
          const items = job.result?.items ?? {};
          for (const [id, item] of Object.entries(items)) {
            hydrated[id] = {
              status: item.status,
              message: item.message,
              error_type: item.error_type ?? null,
            };
          }
        }
        if (Object.keys(hydrated).length > 0) {
          setTestResults((prev) => ({ ...hydrated, ...prev }));
        }

        const activeOps = recentOps.filter((job) => job.status === 'queued' || job.status === 'running');
        const activeBatch = activeOps.find((job) => job.operation_type === 'api_key_validate_all');
        if (activeBatch) {
          setBatchJobId(activeBatch.id);
          setValidatingAll(true);
          setValidationProgress({
            current: activeBatch.progress_current,
            total: activeBatch.progress_total,
          });
          void pollOperation(activeBatch.id, (updated) => {
            const items = updated.result?.items ?? {};
            setTestResults((prev) => {
              const next = { ...prev };
              for (const [id, item] of Object.entries(items)) {
                next[id] = {
                  status: item.status,
                  message: item.message,
                  error_type: item.error_type ?? null,
                };
              }
              return next;
            });
            setKeys((prev) =>
              prev.map((key) => {
                const item = items[key.id];
                if (!item) return key;
                if (item.status === 'success') return { ...key, is_valid: true };
                if (item.status === 'failed') return { ...key, is_valid: false };
                return key;
              }),
            );
            setValidationProgress({
              current: updated.progress_current,
              total: updated.progress_total,
            });
          }).then(() => {
            setBatchJobId(null);
            setValidatingAll(false);
            setValidationProgress(null);
            void api.getApiKeys().then(setKeys).catch(() => undefined);
          });
        }

        for (const job of activeOps.filter((item) => item.operation_type === 'api_key_test')) {
          const keyId = String(job.payload?.key_id ?? '');
          if (!keyId) continue;
          setTestingKeyId(keyId);
          void pollOperation(job.id, (updated) => {
            const item = updated.result?.items?.[keyId];
            if (!item) return;
            setTestResults((prev) => ({
              ...prev,
              [keyId]: {
                status: item.status,
                message: item.message,
                error_type: item.error_type ?? null,
              },
            }));
            if (item.status !== 'busy') {
              setKeys((prev) =>
                prev.map((key) =>
                  key.id === keyId ? { ...key, is_valid: item.status === 'success' } : key,
                ),
              );
            }
          }).finally(() => setTestingKeyId(null));
        }
      } catch (err) {
        console.error('Failed to load settings data', err);
        toast({ title: 'Failed to load settings', type: 'error' });
      } finally {
        setLoading(false);
      }
    }
    loadData();
  }, [toast]);

  const isCustomEndpoint = provider === 'openai_compatible';

  const resetKeyForm = () => {
    setLabel('');
    setApiKey('');
    setBaseUrl('');
    setModelHints('');
    setProvider('openai');
    setFormErrors({});
  };

  const handleToggleAddForm = () => {
    if (showAddForm && !editingKeyId) {
      setShowAddForm(false);
      return;
    }
    setEditingKeyId(null);
    resetKeyForm();
    setShowAddForm(true);
  };

  const handleStartEdit = (key: ApiKey) => {
    setEditingKeyId(key.id);
    setProvider('openai_compatible');
    setLabel(key.label);
    setApiKey('');
    setBaseUrl(key.base_url ?? '');
    setModelHints((key.model_hints ?? []).join(', '));
    setFormErrors({});
    setShowAddForm(true);
  };

  const handleCancelForm = () => {
    setShowAddForm(false);
    setEditingKeyId(null);
    resetKeyForm();
  };

  const handleValidateAndSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormErrors({});

    if (!label.trim()) {
      setFormErrors(prev => ({ ...prev, label: 'Label is required' }));
      return;
    }
    if (isCustomEndpoint && !baseUrl.trim()) {
      setFormErrors(prev => ({ ...prev, base_url: 'Base URL is required' }));
      return;
    }
    if (!isCustomEndpoint && !apiKey.trim()) {
      setFormErrors(prev => ({ ...prev, api_key: 'API Key is required' }));
      return;
    }

    const hints = modelHints
      .split(',')
      .map((value) => value.trim())
      .filter(Boolean);

    setSubmitting(true);
    try {
      const valResult = await api.validateForm({
        provider,
        api_key: apiKey,
        label,
        base_url: isCustomEndpoint ? baseUrl : null,
        model_hints: isCustomEndpoint ? hints : [],
      });
      if (!valResult.valid) {
        setFormErrors(valResult.errors);
        setSubmitting(false);
        return;
      }

      if (editingKeyId) {
        const updated = await api.updateApiKey(editingKeyId, {
          label: label.trim(),
          ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
          base_url: baseUrl,
          model_hints: hints,
        });
        setKeys(prev => prev.map(key => (key.id === editingKeyId ? updated : key)));
        setTestResults(prev => {
          const next = { ...prev };
          delete next[editingKeyId];
          return next;
        });
        toast({ title: 'Custom endpoint updated successfully', type: 'success' });
      } else {
        const newKey = await api.createApiKey({
          provider,
          label,
          api_key: apiKey || null,
          endpoint_kind: isCustomEndpoint ? 'openai_compatible' : 'provider',
          base_url: isCustomEndpoint ? baseUrl : null,
          model_hints: isCustomEndpoint ? hints : [],
        });
        setKeys(prev => [newKey, ...prev]);
        toast({ title: 'API Key added successfully', type: 'success' });
      }

      setShowAddForm(false);
      setEditingKeyId(null);
      resetKeyForm();
    } catch (err) {
      const { response } = err as { response?: { data?: { detail?: string } } };
      console.error('Failed to add API key', err);
      const errMsg = response?.data?.detail || 'Failed to validate or save the API Key.';
      setFormErrors({ api_key: errMsg });
      toast({ title: errMsg, type: 'error' });
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async (id: string) => {
    trashIconRefs.current[id]?.startAnimation();
    try {
      await api.deleteApiKey(id);
      setKeys(prev => prev.filter(k => k.id !== id));
      toast({ title: 'API Key deleted', type: 'success' });
    } catch (err) {
      console.error('Failed to delete key', err);
      toast({ title: 'Failed to delete API Key', type: 'error' });
    } finally {
      trashIconRefs.current[id]?.stopAnimation();
      setDeleteConfirmId(null);
    }
  };

  const handleTestKey = async (id: string) => {
    setTestingKeyId(id);
    refreshIconRefs.current[id]?.startAnimation();

    try {
      const job = await api.testApiKey(id);
      const final = await pollOperation(job.id, (updated) => {
        const item = updated.result?.items?.[id];
        if (!item) return;
        setTestResults((prev) => ({
          ...prev,
          [id]: {
            status: item.status,
            message: item.message,
            error_type: item.error_type ?? null,
          },
        }));
        if (item.status !== 'busy') {
          setKeys((prev) =>
            prev.map((key) =>
              key.id === id ? { ...key, is_valid: item.status === 'success' } : key,
            ),
          );
        }
      });
      const item = final.result?.items?.[id];
      toast({
        title: `Test ${item?.status ?? final.status}`,
        description: item?.message ?? final.error_text ?? 'Connectivity test finished.',
        type: item?.status === 'success' ? 'success' : 'error',
      });
      void api.getApiKeys().then(setKeys).catch(() => undefined);
    } catch (err) {
      const { response } = err as { response?: { data?: { detail?: string } } };
      console.error('Failed to test key', err);
      const errMsg = response?.data?.detail || 'Connectivity test failed.';
      setTestResults((prev) => ({ ...prev, [id]: { status: 'failed', message: errMsg } }));
      setKeys((prev) => prev.map((key) => (key.id === id ? { ...key, is_valid: false } : key)));
      toast({ title: 'Test failed', description: errMsg, type: 'error' });
    } finally {
      setTestingKeyId(null);
      refreshIconRefs.current[id]?.stopAnimation();
    }
  };

  const handleLoadHealth = async (id: string) => {
    if (healthData[id]) {
      setHealthKeyId(healthKeyId === id ? null : id);
      return;
    }
    try {
      const data = await api.getKeyHealth(id);
      setHealthData(prev => ({ ...prev, [id]: data }));
      setHealthKeyId(id);
    } catch {
      toast({ title: 'Failed to load health data', type: 'error' });
    }
  };

  const handleValidateAll = async () => {
    if (validatingAll || batchJobId) return;
    if (keys.length === 0) {
      toast({ title: 'No API keys to validate.', type: 'info' });
      return;
    }
    setValidatingAll(true);
    setValidationProgress({ current: 0, total: keys.length });
    try {
      const job = await api.validateAllKeys();
      setBatchJobId(job.id);
      const final = await pollOperation(job.id, (updated) => {
        const items = updated.result?.items ?? {};
        setTestResults((prev) => {
          const next = { ...prev };
          for (const [id, item] of Object.entries(items)) {
            next[id] = {
              status: item.status,
              message: item.message,
              error_type: item.error_type ?? null,
            };
          }
          return next;
        });
        setKeys((prev) =>
          prev.map((key) => {
            const item = items[key.id];
            if (!item) return key;
            if (item.status === 'success') return { ...key, is_valid: true };
            if (item.status === 'failed') return { ...key, is_valid: false };
            return key;
          }),
        );
        setValidationProgress({
          current: updated.progress_current,
          total: updated.progress_total || keys.length,
        });
      });
      const summary = final.result?.summary ?? {
        total: keys.length,
        succeeded: 0,
        failed: 0,
        busy: 0,
      };
      const parts: string[] = [];
      if (summary.succeeded > 0) parts.push(`${summary.succeeded} valid`);
      if (summary.failed > 0) parts.push(`${summary.failed} failed`);
      if (summary.busy > 0) parts.push(`${summary.busy} temporarily unavailable`);
      const detail = parts.length > 0 ? parts.join(' · ') : 'No results returned.';
      const hasProblems = summary.failed > 0 || summary.busy > 0;
      toast({
        title: `Validation complete: ${detail}`,
        type: hasProblems ? 'error' : 'success',
      });
      setBatchJobId(null);
      void api.getApiKeys().then(setKeys).catch(() => undefined);
    } catch (err) {
      const { response, code, message } = err as {
        code?: string;
        message?: unknown;
        response?: { status?: number; data?: { detail?: string } };
      };
      const status = response?.status;
      const detail = response?.data?.detail;
      if (status === 401) {
        toast({ title: 'Session expired. Please sign in again.', description: detail, type: 'error' });
      } else if (code === 'ECONNABORTED' || (typeof message === 'string' && message.toLowerCase().includes('timeout'))) {
        toast({ title: 'Validation timed out. Please try again.', description: detail, type: 'error' });
      } else if (!response) {
        toast({ title: 'Unable to reach the validation service.', description: typeof message === 'string' ? message : undefined, type: 'error' });
      } else if (status !== undefined && status >= 500) {
        toast({ title: 'Validation service encountered an error. Please try again.', description: detail, type: 'error' });
      } else {
        toast({ title: detail || 'Validation failed. Please try again.', type: 'error' });
      }
    } finally {
      setValidatingAll(false);
      setValidationProgress(null);
      setBatchJobId(null);
    }
  };

  const getProviderLabel = (prov: string) => {
    const names: Record<string, string> = {
      openai: 'OpenAI', anthropic: 'Claude', gemini: 'Gemini',
      groq: 'Groq', deepseek: 'DeepSeek', grok: 'Grok',
      openrouter: 'OpenRouter',
      trustedrouter: 'TrustedRouter',
      'aiapi-network': 'AI API (aiapi.network)',
      ollama: 'Ollama', ollama_cloud: 'Ollama Cloud', cohere: 'Cohere', mistral: 'Mistral',
      nvidia: 'NVIDIA NIM',
      nvidia_nim: 'NVIDIA NIM',
      openai_compatible: 'Custom OpenAI-compatible',
    };
    return names[prov.toLowerCase()] || prov;
  };

  if (loading) {
    return (
      <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8 flex flex-col items-center justify-center min-h-[50vh]">
        <LoaderIcon size={24} className="text-brand mb-2 animate-spin" />
        <span className="text-sm text-muted-foreground">Loading settings...</span>
      </div>
    );
  }

  return (
    <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8">
      <PageHeader
        title="API keys"
        support="Manage credentials for multi-provider LLM support. Keys are encrypted with AES-256."
        icon={<KeyIcon size={28} className="text-brand" />}
        actions={
          <div className="flex gap-2">
            <button
              onClick={handleValidateAll}
              disabled={validatingAll}
              className="flex items-center gap-2 px-4 py-2 bg-background text-foreground hover:bg-surface-2 border border-border rounded-lg text-sm font-medium transition-colors disabled:opacity-50"
            >
              {validatingAll ? <LoaderIcon size={14} className="animate-spin" /> : <LoaderCircleIcon size={14} />}
              {validatingAll && validationProgress
                ? `Validating ${validationProgress.current}/${validationProgress.total}...`
                : validatingAll
                  ? 'Validating...'
                  : 'Validate all'}
            </button>
            {addEnabled && (
              <button
                onClick={handleToggleAddForm}
                onMouseEnter={() => plusIconRef.current?.startAnimation()}
                onMouseLeave={() => plusIconRef.current?.stopAnimation()}
                className="flex items-center gap-2 px-4 py-2 bg-brand-solid text-brand-foreground hover:bg-brand-solid-hover rounded-lg text-sm font-medium transition-colors shrink-0"
              >
                <PlusIcon ref={plusIconRef} size={16} isAnimated={false} />
                Add key
              </button>
            )}
          </div>
        }
      />
      <SettingsShell />

      {!addEnabled && (
        <FeatureUnavailable
          status={addKeys.status}
          message={addKeys.message}
          title="Adding API keys is unavailable"
          className="mb-8"
        />
      )}

      {/* Add Key Form */}
      {showAddForm && addEnabled && (
        <div className="mb-8 p-6 rounded-xl border border-border bg-surface-1 shadow-sm shadow-black/5 relative overflow-hidden transition-all duration-300">
          <div className="absolute top-0 left-0 right-0 h-[2px] bg-gradient-to-r from-brand to-brand-hover" />
          <h2 className="text-lg font-bold text-foreground mb-4">
            {editingKeyId ? 'Edit custom OpenAI-compatible endpoint' : 'Add encrypted API key'}
          </h2>

          <form onSubmit={handleValidateAndSubmit} className="space-y-4">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label className="block text-xs font-semibold text-muted-foreground mb-1.5">Provider</label>
                <div className="relative flex items-center">
                  <div className="absolute left-3 pointer-events-none flex items-center justify-center">
                    <ProviderIcon slug={provider} size={16} />
                  </div>
                    <select
                    value={provider}
                    onChange={(e) => setProvider(e.target.value)}
                    disabled={Boolean(editingKeyId)}
                    title={editingKeyId ? 'Provider cannot be changed while editing an endpoint' : undefined}
                    className="w-full pl-9 pr-3 py-2 bg-surface-2 border border-border rounded-lg text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-brand/40 focus:border-brand/60 transition-colors cursor-pointer disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    {providers.length === 0 && (
                      <option value={provider}>{provider}</option>
                    )}
                    {providers.map((p) => {
                      const blocked =
                        !p.is_enabled ||
                        p.status !== 'available' ||
                        !p.allow_key_addition;
                      const reason =
                        p.status_message ||
                        (blocked ? 'Unavailable' : '');
                      return (
                        <option key={p.slug} value={p.slug} disabled={blocked}>
                          {p.display_name}
                          {blocked ? ` (${reason})` : ''}
                        </option>
                      );
                    })}
                    {!providers.some((p) => p.slug === 'mistral') && (
                      <option value="mistral">Mistral</option>
                    )}
                    {customEndpointsEnabled &&
                      !providers.some((p) => p.slug === 'openai_compatible') && (
                        <option value="openai_compatible">Custom OpenAI-compatible</option>
                      )}
                  </select>
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-muted-foreground mb-1.5">Label (for example, My prod key)</label>
                <input
                  type="text"
                  placeholder="Key Label"
                  value={label}
                  onChange={(e) => setLabel(e.target.value)}
                  className={`w-full px-3 py-2 bg-surface-2 border rounded-lg text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-brand/40 focus:border-brand/60 transition-colors ${
                    formErrors.label ? 'border-error/50' : 'border-border'
                  }`}
                />
                {formErrors.label && (
                  <p className="mt-1 text-xs text-error">{formErrors.label}</p>
                )}
              </div>
            </div>

            {isCustomEndpoint && (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs font-semibold text-muted-foreground mb-1.5">Base URL</label>
                  <input
                    type="url"
                    placeholder="https://gateway.example.com/v1"
                    value={baseUrl}
                    onChange={(e) => setBaseUrl(e.target.value)}
                    className={`w-full px-3 py-2 bg-surface-2 border rounded-lg text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-brand/40 focus:border-brand/60 transition-colors ${
                      formErrors.base_url ? 'border-error/50' : 'border-border'
                    }`}
                  />
                  {formErrors.base_url ? (
                    <p className="mt-1 text-xs text-error">{formErrors.base_url}</p>
                  ) : (
                    <p className="mt-1 text-xs text-muted-foreground">HTTPS public endpoints only in cloud deployments.</p>
                  )}
                </div>
                <div>
                  <label className="block text-xs font-semibold text-muted-foreground mb-1.5">Model IDs (optional)</label>
                  <input
                    type="text"
                    placeholder="model-a, model-b"
                    value={modelHints}
                    onChange={(e) => setModelHints(e.target.value)}
                    className={`w-full px-3 py-2 bg-surface-2 border rounded-lg text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-brand/40 focus:border-brand/60 transition-colors ${
                      formErrors.model_hints ? 'border-error/50' : 'border-border'
                    }`}
                  />
                  {formErrors.model_hints && (
                    <p className="mt-1 text-xs text-error">{formErrors.model_hints}</p>
                  )}
                </div>
              </div>
            )}

            <div>
              <label className="block text-xs font-semibold text-muted-foreground mb-1.5">
                API key value{isCustomEndpoint ? ' (optional)' : ''}
              </label>
              <input
                type="password"
                placeholder={isCustomEndpoint ? 'Leave blank if the endpoint does not require auth' : 'sk-proj-...'}
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                className={`w-full px-3 py-2 bg-surface-2 border rounded-lg text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-brand/40 focus:border-brand/60 transition-colors ${
                  formErrors.api_key ? 'border-error/50' : 'border-border'
                }`}
              />
              {formErrors.api_key && (
                <p className="mt-1 text-xs text-error">{formErrors.api_key}</p>
              )}
            </div>

            <div className="flex justify-end gap-3 pt-2">
              <button
                type="button"
                onClick={handleCancelForm}
                className="px-4 py-2 text-sm font-medium text-muted-foreground hover:text-foreground hover:bg-foreground/[0.07] rounded-lg transition-colors"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submitting}
                className="px-4 py-2 bg-brand-solid text-brand-foreground hover:bg-brand-solid-hover disabled:opacity-50 rounded-lg text-sm font-medium transition-colors flex items-center gap-2"
              >
                {submitting && <LoaderIcon size={14} className="animate-spin" />}
                {editingKeyId ? 'Save changes' : 'Validate & Save'}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Keys List */}
      <div className="space-y-4">
        <h2 className="text-lg font-bold text-foreground">Registered API Credentials</h2>

        {keys.length === 0 ? (
          <div className="rounded-xl border border-border bg-surface-1 p-8 text-center">
            <KeyIcon size={32} className="text-muted-foreground mx-auto mb-3" />
            <h3 className="font-bold text-foreground">No API keys registered</h3>
            <p className="mt-1 text-sm text-muted-foreground">
              Add a key to begin using alternative models for PR reviews.
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {keys.map((key) => {
              const testResult = testResults[key.id];
              const keyHealth = healthData[key.id];
              return (
                <div
                  key={key.id}
                  className="cursor-target rounded-xl border border-border bg-surface-1 p-5 transition-colors hover:border-brand/30 relative"
                >
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2.5 flex-wrap">
                        <span className="font-bold text-foreground text-base">{key.label}</span>
                        <span className="flex items-center gap-1.5 text-xs font-semibold px-2 py-0.5 rounded-full bg-muted text-muted-foreground border border-border">
                          <ProviderIcon slug={key.provider} size={12} />
                          {getProviderLabel(key.provider)}
                        </span>

                        {key.is_valid !== null && (
                          <span className={`inline-flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full border ${
                            key.is_valid
                              ? 'bg-success/10 border-success/30 text-success'
                              : 'bg-error/10 border-error/30 text-error'
                          }`}>
                            {key.is_valid ? (
                              <CircleCheckIcon size={12} />
                            ) : (
                              <TriangleAlertIcon size={12} />
                            )}
                            {key.is_valid ? 'Active' : 'Inactive'}
                          </span>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-2 mt-2 text-xs font-mono text-muted-foreground">
                        <span>Masked Key: {key.masked_key}</span>
                        <span className="text-border">&#183;</span>
                        <span>Added: {new Date(key.created_at).toLocaleDateString()}</span>
                        {key.base_url && (
                          <>
                            <span className="text-border">&#183;</span>
                            <span className="truncate max-w-[28rem]">{key.base_url}</span>
                          </>
                        )}
                      </div>
                    </div>

                    {/* Actions */}
                    <div className="flex flex-col items-end gap-2 shrink-0">
                      <div className="flex items-center gap-2">
                        {(key.endpoint_kind === 'openai_compatible' ||
                          key.provider === 'openai_compatible') && (
                          <button
                            onClick={() => handleStartEdit(key)}
                            className="p-2 text-muted-foreground hover:text-foreground hover:bg-foreground/[0.07] rounded-lg transition-colors text-xs font-semibold border border-border"
                            title="Edit endpoint configuration"
                          >
                            Edit
                          </button>
                        )}

                        <button
                          onClick={() => handleTestKey(key.id)}
                          disabled={testingKeyId === key.id || validatingAll}
                          onMouseEnter={() => refreshIconRefs.current[key.id]?.startAnimation()}
                          onMouseLeave={() => refreshIconRefs.current[key.id]?.stopAnimation()}
                          className="p-2 text-muted-foreground hover:text-foreground hover:bg-foreground/[0.07] rounded-lg transition-colors flex items-center gap-1.5 text-xs font-semibold border border-border disabled:opacity-50"
                          title="Test key connectivity"
                        >
                          <LoaderCircleIcon
                            ref={(el) => { refreshIconRefs.current[key.id] = el; }}
                            size={14}
                            isAnimated={false}
                            className={testingKeyId === key.id ? 'animate-spin text-brand' : ''}
                          />
                          {testingKeyId === key.id ? 'Testing...' : 'Test'}
                        </button>

                        <button
                          onClick={() => handleLoadHealth(key.id)}
                          className="p-2 text-muted-foreground hover:text-foreground hover:bg-foreground/[0.07] rounded-lg transition-colors text-xs font-semibold border border-border"
                          title="View health history"
                        >
                          Health
                        </button>

                        <button
                          onClick={() => setDeleteConfirmId(key.id)}
                          onMouseEnter={() => trashIconRefs.current[key.id]?.startAnimation()}
                          onMouseLeave={() => trashIconRefs.current[key.id]?.stopAnimation()}
                          className="p-2 text-muted-foreground hover:text-error hover:bg-error/10 rounded-lg transition-colors border border-border"
                          title="Delete key"
                        >
                          <TrashIcon
                            ref={(el) => { trashIconRefs.current[key.id] = el; }}
                            size={14}
                            isAnimated={false}
                          />
                        </button>
                      </div>

                      {deleteConfirmId === key.id && (
                        <div className="flex items-center gap-2 mt-2 animate-fade-in bg-error/10 border border-error/20 p-2 rounded-lg">
                          <span className="text-xs text-error font-medium">Delete key?</span>
                          <button onClick={() => handleDelete(key.id)} className="text-xs bg-error text-white px-3 py-1.5 rounded-md">Yes</button>
                          <button onClick={() => setDeleteConfirmId(null)} className="text-xs bg-surface-2 text-foreground px-3 py-1.5 rounded-md">No</button>
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Connection Test Banner */}
                  {testResult && (
                    <div className={`mt-3 p-3 border rounded-lg text-xs flex items-start gap-2 ${
                      testResult.status === 'success'
                        ? 'bg-success/10 border-success/30 text-success'
                        : testResult.status === 'busy'
                          ? 'bg-warning/10 border-warning/30 text-warning'
                          : 'bg-error/10 border-error/30 text-error'
                    }`}>
                      {testResult.status === 'success' ? (
                        <CircleCheckIcon size={14} className="shrink-0 mt-0.5" />
                      ) : (
                        <TriangleAlertIcon size={14} className="shrink-0 mt-0.5" />
                      )}
                      <div>
                        <span className="font-bold mr-1">
                          Test {testResult.status}:
                        </span>
                        {testResult.message}
                      </div>
                    </div>
                  )}

                  {/* Health History */}
                  {healthKeyId === key.id && keyHealth && (
                    <div className="mt-3 p-3 border border-border rounded-lg bg-surface-2">
                      <div className="text-xs font-semibold text-muted-foreground mb-2">Health History</div>
                      {keyHealth.length === 0 ? (
                        <p className="text-xs text-muted-foreground">No health records yet.</p>
                      ) : (
                        <div className="space-y-1">
                          {keyHealth.slice(0, 5).map((h) => (
                            <div key={h.id} className="flex items-center justify-between text-xs">
                              <span className={`font-medium ${h.status === 'healthy' ? 'text-success' : h.status === 'busy' ? 'text-warning' : 'text-error'}`}>{h.status}</span>
                              <span className="text-muted-foreground">{h.latency_ms ? `${h.latency_ms.toFixed(0)}ms` : '-'}</span>
                              <span className="text-muted-foreground">{new Date(h.checked_at).toLocaleString()}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
