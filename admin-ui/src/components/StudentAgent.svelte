<script lang="ts">
  import { onMount } from 'svelte';
  import { studentAgentAccess, studentAgentBehavior, type AgentAccess, type AgentBehavior } from '../api';
  import Button from '../lib/components/ui/button/Button.svelte';

  let { studentId }: { studentId: string } = $props();
  let access = $state<AgentAccess | null>(null);
  let behavior = $state<AgentBehavior | null>(null);
  let enabled = $state(false);
  let models = $state<string[]>([]);
  let limit = $state<number | undefined>();
  let accessBusy = $state(false);
  let behaviorBusy = $state(false);
  let accessError = $state('');
  let behaviorError = $state('');
  let accessNotice = $state('');
  let behaviorNotice = $state('');

  function showAccess(value: AgentAccess) {
    access = value;
    enabled = value.enabled;
    models = value.models.filter(model => value.model_options.includes(model));
    limit = value.token_limit ?? undefined;
  }

  async function loadAccess() {
    accessBusy = true;
    accessError = '';
    try { showAccess(await studentAgentAccess(studentId)); }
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
      showAccess(await studentAgentAccess(studentId, enabled
        ? { enabled: true, models, token_limit: limit! }
        : { enabled: false }));
      accessNotice = 'Доступ обновлён.';
    } catch (e) { accessError = (e as Error).message; }
    finally { accessBusy = false; }
  }

  async function loadBehavior() {
    behaviorBusy = true;
    behaviorError = '';
    try { behavior = await studentAgentBehavior(studentId); }
    catch (e) { behaviorError = (e as Error).message; }
    finally { behaviorBusy = false; }
  }

  async function saveBehavior(event: SubmitEvent) {
    event.preventDefault();
    if (!behavior || behaviorBusy) return;
    behaviorBusy = true;
    behaviorError = behaviorNotice = '';
    try {
      behavior = await studentAgentBehavior(studentId, { ...behavior });
      behaviorNotice = 'Настройки агента сохранены.';
    } catch (e) { behaviorError = (e as Error).message; }
    finally { behaviorBusy = false; }
  }

  onMount(() => { void loadAccess(); void loadBehavior(); });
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
          {/if}
          {#if access.window}<p class="admin-subtitle">Окно учёта {access.window}{access.tokens_used !== null ? ` · использовано ${access.tokens_used.toLocaleString('ru-RU')} токенов` : ''}</p>{/if}
          <Button type="submit" disabled={accessBusy}>{accessBusy ? 'Сохраняю…' : 'Сохранить доступ'}</Button>
        </fieldset>
      {:else if access}
        <p class="admin-notice">Bifrost не настроен. Доступ и квоты можно задать после подключения шлюза.</p>
      {:else if accessBusy}<p class="admin-subtitle" role="status">Загружаю доступ…</p>
      {:else}<Button type="button" variant="outline" onclick={loadAccess}>Повторить</Button>{/if}
    </form>

    <form class="admin-panel agent-card" onsubmit={saveBehavior}>
      <h3>Поведение агента в Cogito</h3>
      {#if behaviorError}<p class="admin-notice error" role="alert">{behaviorError}</p>{/if}
      {#if behaviorNotice}<p class="admin-notice" role="status">{behaviorNotice}</p>{/if}
      {#if behavior}
        <fieldset disabled={behaviorBusy}>
          <label class="admin-field">Инструкции для агента<textarea rows="4" maxlength="4000" bind:value={behavior.instructions}></textarea></label>
          <label class="admin-toggle"><input type="checkbox" bind:checked={behavior.require_read_approval} /> Запрашивать разрешение на чтение файлов</label>
          <label class="admin-toggle"><input type="checkbox" bind:checked={behavior.allow_edits} /> Разрешить предлагать правки</label>
          <label class="admin-toggle"><input type="checkbox" bind:checked={behavior.allow_skills} /> Разрешить skills проекта</label>
          <label class="admin-toggle"><input type="checkbox" bind:checked={behavior.allow_docs_mcp} /> Разрешить поиск в документации через MCP</label>
          <Button type="submit" disabled={behaviorBusy}>{behaviorBusy ? 'Сохраняю…' : 'Сохранить поведение'}</Button>
        </fieldset>
      {:else if behaviorBusy}<p class="admin-subtitle" role="status">Загружаю настройки…</p>
      {:else}<Button type="button" variant="outline" onclick={loadBehavior}>Повторить</Button>{/if}
    </form>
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
</style>
