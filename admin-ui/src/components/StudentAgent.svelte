<script lang="ts">
  import { onMount } from 'svelte';
  import { request, type AgentAccess } from '../api';
  import Button from '../lib/components/ui/button/Button.svelte';
  import PolicyPicker from './PolicyPicker.svelte';

  let { studentId }: { studentId: string } = $props();
  type Access = AgentAccess & { has_key: boolean; suspended: boolean; reset_at: string | null };
  const endpoint = $derived('/admin/vibe/students/' + encodeURIComponent(studentId));
  let access = $state<Access | null>(null);
  let enabled = $state(false);
  let models = $state<string[]>([]);
  let limit = $state<number | undefined>();
  let period = $state<number | undefined>();
  let accessBusy = $state(false);
  let accessError = $state('');
  let accessNotice = $state('');
  const remaining = $derived(access && access.token_limit != null && access.tokens_used != null
    ? Math.max(0, access.token_limit - access.tokens_used) : null);

  function showAccess(value: Access) {
    access = value;
    enabled = value.enabled;
    models = value.models.filter(model => value.model_options.includes(model));
    limit = value.token_limit ?? undefined;
    period = hours(value.window);
  }

  function hours(duration: string | null): number | undefined {
    const match = /^(\d+)h(?:0m(?:0s)?)?$/.exec(duration || '');
    return match ? Number(match[1]) : undefined;
  }

  async function loadAccess() {
    accessBusy = true;
    accessError = '';
    try { showAccess(await request<Access>('GET', endpoint + '/access')); }
    catch (e) { accessError = (e as Error).message; }
    finally { accessBusy = false; }
  }

  async function saveAccess(event: SubmitEvent) {
    event.preventDefault();
    if (accessBusy || !access?.configured) return;
    accessError = accessNotice = '';
    if (enabled && (limit === undefined || !Number.isSafeInteger(limit) || limit < 1 || !models.length)) {
      accessError = 'Выбери модели и укажи целое положительное число токенов.';
      return;
    }
    accessBusy = true;
    try {
      showAccess(await request<Access>('PUT', endpoint + '/access', enabled
        ? { enabled: true, models, token_limit: limit, window_hours: period !== hours(access.window) ? period : undefined }
        : { enabled: false }));
      accessNotice = 'Доступ обновлён.';
    } catch (e) { accessError = (e as Error).message; }
    finally { accessBusy = false; }
  }

  async function changeKey(action: 'rotate' | 'revoke') {
    if (accessBusy || !access?.has_key) return;
    const warning = action === 'rotate'
      ? 'Перевыпустить ключ? Старый ключ перестанет работать. Расход сохранится.'
      : 'Отозвать ключ? Доступ ученика отключится и копии старого ключа перестанут работать.';
    if (!confirm(warning)) return;
    accessBusy = true;
    accessError = accessNotice = '';
    try {
      showAccess(await request<Access>('POST', endpoint + '/key/' + action));
      accessNotice = action === 'rotate' ? 'Ключ перевыпущен. Ученик получит его в кабинете.' : 'Ключ отозван.';
    } catch (e) { accessError = (e as Error).message; }
    finally { accessBusy = false; }
  }

  onMount(() => { void loadAccess(); });
</script>

<section class="admin-stack" aria-labelledby="student-agent-title">
  <h2 id="student-agent-title">Агент Pi</h2>
  <div class="agent-settings">
    <form class="admin-panel agent-card" onsubmit={saveAccess}>
      <h3>Доступ к моделям</h3>
      {#if accessError}<p class="admin-notice error" role="alert">{accessError}</p>{/if}
      {#if accessNotice}<p class="admin-notice" role="status">{accessNotice}</p>{/if}
      {#if access?.configured}
        <fieldset disabled={accessBusy}>
          <label class="admin-toggle"><input type="checkbox" bind:checked={enabled} /> Разрешить доступ</label>
          {#if enabled}
            <fieldset class="agent-models">
              <legend>Разрешённые модели</legend>
              {#each access.model_options as model (model)}
                <label class="admin-toggle"><input type="checkbox" value={model} bind:group={models} /> {model}</label>
              {/each}
            </fieldset>
            <label class="admin-field">Общий лимит токенов<input type="number" min="1" max={Number.MAX_SAFE_INTEGER} step="1" bind:value={limit} required /></label>
            <label class="admin-field">Период, часов<input type="number" min="1" max="87600" step="1" bind:value={period} required /></label>
          {/if}
          {#if access.window}<p class="admin-subtitle">Окно учёта {access.window}{access.tokens_used !== null ? ` · использовано ${access.tokens_used.toLocaleString('ru-RU')} токенов` : ''}</p>{/if}
          {#if remaining !== null}<p class="admin-subtitle">Осталось {remaining.toLocaleString('ru-RU')} токенов{access.reset_at ? ` · сброс ${new Date(access.reset_at).toLocaleString('ru-RU')}` : ''}</p>{/if}
          <Button type="submit" disabled={accessBusy}>{accessBusy ? 'Сохраняю…' : 'Сохранить доступ'}</Button>
          {#if access.has_key}
            <div class="key-actions">
              <Button type="button" variant="outline" onclick={() => changeKey('rotate')} disabled={!access.enabled}>Перевыпустить ключ</Button>
              <Button type="button" variant="destructive" onclick={() => changeKey('revoke')}>Отозвать ключ</Button>
            </div>
          {/if}
          <Button type="button" variant="ghost" onclick={loadAccess}>Обновить расход</Button>
        </fieldset>
      {:else if access}
        <p class="admin-notice">Bifrost не настроен. Доступ и квоты можно задать после подключения шлюза.</p>
      {:else if accessBusy}<p class="admin-subtitle" role="status">Загружаю доступ…</p>
      {:else}<Button type="button" variant="outline" onclick={loadAccess}>Повторить</Button>{/if}
    </form>

    <PolicyPicker {studentId} />
  </div>
</section>

<style>
  .agent-settings { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 320px), 1fr)); gap: 16px; }
  .agent-card, fieldset { display: grid; align-content: start; gap: 12px; min-width: 0; }
  .agent-card h3 { margin: 0; }
  fieldset { margin: 0; padding: 0; border: 0; }
  .agent-models { gap: 6px; }
  .agent-models legend { margin-bottom: 6px; font-weight: 600; }
  .admin-toggle { overflow-wrap: anywhere; }
  .key-actions { display: flex; flex-wrap: wrap; gap: 8px; }
</style>
