<script lang="ts">
  import { onMount } from 'svelte';
  import { request, type ModelRegistrySnapshot } from '../api';
  import Button from '../lib/components/ui/button/Button.svelte';

  type Purpose = 'admin' | 'main' | 'guard';
  type Card = {
    id: string; name: string; context: number | null; tools: boolean | null;
    input_price: string; output_price: string; enabled: boolean;
  };
  type Connection = {
    provider: string; name: string; active: boolean; credential_id: string | null;
    catalog_checked_at: string | null; expires_at: string | null;
    last_used_at: string | null; tested_at: string | null; tested_model: string | null;
  };
  type Registry = Omit<ModelRegistrySnapshot, 'catalog'> & {
    connection?: Connection;
    endpoint?: string;
    connections?: Connection[];
    catalog: Card[];
    assignments?: { purpose: Purpose; provider: string; model: string }[];
    admin_locked: boolean;
    expired: boolean;
    test_usage?: { input_tokens: number | null; output_tokens: number | null; cost_usd?: string };
  };
  type Usage = { student: string; key_id: string; active: boolean; models: string[] };
  const roles: Record<Purpose, string> = { admin: 'Помощник администратора', main: 'Учебный ассистент', guard: 'Проверяющий' };
  const purposes: Purpose[] = ['admin', 'main', 'guard'];
  const api = '/admin/model-registry';
  let registry = $state<Registry | null>(null);
  const connection = $derived(registry?.connection);
  const provider = $derived(connection?.provider ?? 'cogito-opencode-go');
  const currentPath = $derived(api + '/connections/' + encodeURIComponent(provider));
  let name = $state('');
  let newName = $state('');
  let expires = $state('');
  let selected = $state<string[]>([]);
  let credential = $state('');
  let busy = $state(false);
  let error = $state('');
  let notice = $state('');
  let query = $state('');
  let editor = $state<Card | null>(null);
  let usage = $state<Usage[] | null>(null);
  const ready = $derived(!!registry?.credential_saved && connection?.active !== false && !registry?.expired);
  const filtered = $derived(registry?.catalog.filter(model =>
    (model.id + ' ' + model.name).toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())
  ) || []);
  const assigned = $derived(registry?.assignments?.filter(item => item.provider === provider) ?? []);

  function stamp(value?: string | null) {
    return value ? new Date(value).toLocaleString('ru-RU') : '—';
  }
  function expiresAt() {
    return expires ? new Date(expires + 'T23:59:59Z').toISOString() : null;
  }
  function registryBody() {
    return { revision: registry!.revision, ...(provider !== 'cogito-opencode-go' ? { provider } : {}) };
  }
  function choose(id: string, checked: boolean) {
    selected = checked ? [...selected, id] : selected.filter(item => item !== id);
  }
  function onError(cause: unknown) {
    error = cause instanceof Error ? cause.message : 'Операцию не удалось завершить.';
  }
  async function update(action: () => Promise<Registry>, success = '') {
    if (busy) return;
    busy = true;
    error = notice = credential = '';
    try {
      const result = await action();
      const changed = result.connection?.provider !== registry?.connection?.provider;
      registry = result;
      name = result.connection?.name ?? '';
      expires = result.connection?.expires_at?.slice(0, 10) ?? '';
      selected = result.published_models.filter(id => result.catalog.some(model => model.id === id));
      usage = null;
      if (changed) query = '';
      if (editor) {
        const card = result.catalog.find(item => item.id === editor?.id);
        editor = changed || !card ? null : { ...card };
      }
      notice = success;
    } catch (cause) {
      onError(cause);
    } finally { busy = false; }
  }
  function reload(id = provider) {
    const suffix = id === 'cogito-opencode-go' ? '' : '?provider=' + encodeURIComponent(id);
    return update(() => request<Registry>('GET', api + suffix));
  }
  function create(event: SubmitEvent) {
    event.preventDefault();
    const label = newName.trim();
    if (!label) return;
    void update(() => request<Registry>('POST', api + '/connections', { name: label }), 'Подключение создано.');
    newName = '';
  }
  function refresh(event: SubmitEvent) {
    event.preventDefault();
    const key = credential.trim() || undefined;
    if (key && registry?.credential_saved && !confirm('Проверить и заменить ключ во всех назначениях этого подключения?')) return;
    void update(() => request<Registry>('POST', api + '/opencode-go/catalog', {
      ...registryBody(), api_key: key, expires_at: key && expires ? expiresAt() : undefined,
    }), 'Каталог обновлён.');
  }
  async function loadUsage() {
    if (busy) return false;
    busy = true;
    error = '';
    try {
      usage = await request<Usage[]>('GET', currentPath + '/usage');
      return true;
    } catch (cause) { onError(cause); return false; }
    finally { busy = false; }
  }
  async function affected(question: string, models: string[]) {
    if (!await loadUsage()) return false;
    const impacted = usage?.filter(item => item.models.some(id => models.includes(id))) ?? [];
    const detail = impacted.map(item => item.student + ' · ' + item.key_id).join('\n');
    return confirm([question, 'Модели — ' + (models.join(', ') || 'нет'), 'Ключей учеников — ' + impacted.length, detail].join('\n'));
  }
  async function configure(active: boolean) {
    if (!registry) return;
    if (!active && connection?.active && !await affected('Приостановить подключение и снять публикацию в Pi?', registry.published_models)) return;
    void update(() => request<Registry>('PUT', currentPath, {
      revision: registry!.revision, name, active, expires_at: expiresAt(),
    }), 'Подключение обновлено.');
  }
  async function revoke() {
    if (!registry || !await affected('Удалить ключ из Cogito и Bifrost? В OpenCode Console отзови ключ отдельно.', registry.published_models)) return;
    void update(() => request<Registry>('POST', currentPath + '/revoke', { revision: registry!.revision }), 'Ключ отключён.');
  }
  async function apply(event: SubmitEvent) {
    event.preventDefault();
    if (!registry) return;
    const models = [...selected];
    const removed = registry.published_models.filter(item => !models.includes(item));
    if (removed.length && !await affected('Снять эти модели с публикации в Pi?', removed)) return;
    void update(() => request<Registry>('PUT', api + '/opencode-go/models', {
      ...registryBody(), models,
    }), models.length ? 'Модели доступны для выдачи ученикам.' : 'Модели сняты с публикации.');
  }
  function saveModel(event: SubmitEvent) {
    event.preventDefault();
    if (!editor || !registry) return;
    const { id, name, input_price, output_price, enabled } = editor;
    void update(() => request<Registry>('PUT', currentPath + '/model', {
      revision: registry!.revision, model: id, name, input_price, output_price, enabled,
    }), 'Карточка модели сохранена.');
  }
  function testModel(id: string) {
    if (!confirm('Отправить короткий тестовый запрос? Он учитывается в квоте провайдера.')) return;
    void update(() => request<Registry>('POST', currentPath + '/test', {
      revision: registry!.revision, model: id,
    }), 'Тестовый запрос выполнен.');
  }
  function assign(purpose: Purpose, model: string | null) {
    const old = registry?.assignments?.find(item => item.purpose === purpose);
    const detail = old ? `Сейчас — ${old.provider}/${old.model}. ` : '';
    if (!confirm(`${detail}${roles[purpose]} — ${model || 'вернуться к ручным настройкам'}?`)) return;
    void update(() => request<Registry>('PUT', currentPath + '/assignment', {
      revision: registry!.revision, model, purpose,
      expected_provider: old?.provider, expected_model: old?.model,
    }), 'Назначение обновлено.');
  }
  onMount(() => { void reload(); });
</script>

<section class="admin-stack">
  {#if error}<p class="admin-notice error" role="alert">{error}</p>{/if}
  {#if notice}<p class="admin-notice" role="status">{notice}</p>{/if}
  {#if registry}
    <div class="admin-panel registry-card">
      <div class="registry-title">
        <h2>Подключения OpenCode Go</h2>
        <span class="admin-badge">{connection?.active === false ? 'Приостановлено' : registry.credential_saved ? 'Ключ сохранён' : 'Ключ не задан'}</span>
      </div>
      <div class="columns">
        <label class="admin-field">Подключение
          <select value={provider} disabled={busy} onchange={event => reload(event.currentTarget.value)}>
            {#each registry.connections ?? [] as entry (entry.provider)}
              <option value={entry.provider}>{entry.name}{entry.active ? '' : ' · на паузе'}</option>
            {/each}
          </select>
          <small>{registry.endpoint}</small>
        </label>
        <form class="registry-actions" onsubmit={create}>
          <label class="admin-field">Новое подключение<input maxlength="100" required placeholder="Например, школа Python" disabled={busy} bind:value={newName} /></label>
          <Button type="submit" variant="outline" disabled={busy || !newName.trim()}>Добавить</Button>
        </form>
      </div>
      {#if registry.revision > 0}
        <div class="registry-actions">
          <label class="admin-field">Название<input maxlength="100" bind:value={name} disabled={busy} /></label>
          <label class="admin-field">Срок действия ключа, UTC<input type="date" bind:value={expires} disabled={busy} /></label>
          <Button type="button" variant="outline" disabled={busy || !name.trim()} onclick={() => configure(connection?.active !== false)}>Сохранить</Button>
          <Button type="button" variant="outline" disabled={busy || !!assigned.length} onclick={() => configure(!connection?.active)}>{connection?.active ? 'Приостановить' : 'Возобновить'}</Button>
        </div>
      {/if}
      <form class="registry-form" onsubmit={refresh}>
        <label class="admin-field">Ключ сервисного аккаунта OpenCode Go
          <input type="password" autocomplete="new-password" maxlength="4096" bind:value={credential}
            placeholder={registry.credential_saved ? 'Оставь пустым, чтобы использовать сохранённый ключ' : 'Ключ из OpenCode Console'}
            disabled={busy || !registry.vault_ready} required={!registry.credential_saved} />
        </label>
        {#if !registry.vault_ready}<p class="admin-notice">Хранилище ждёт ключ шифрования настроек сервера.</p>{/if}
        {#if registry.expired}<p class="admin-notice error">Срок действия ключа истёк.</p>{/if}
        <div class="registry-actions">
          <Button type="submit" disabled={busy || !registry.vault_ready}>
            {credential ? 'Проверить ключ и загрузить модели' : 'Обновить каталог'}
          </Button>
          <Button type="button" variant="outline" disabled={busy} onclick={() => reload()}>Перечитать</Button>
          {#if registry.credential_saved}
            <Button type="button" variant="destructive" disabled={busy || !!assigned.length} onclick={revoke}>Отключить ключ</Button>
          {/if}
        </div>
        {#if connection?.credential_id}
          <small>Ключ {connection.credential_id} · последнее успешное обращение из Cogito {stamp(connection.last_used_at)}</small>
        {/if}
        <small>Проверка каталога {stamp(connection?.catalog_checked_at)} · тестовый вызов {stamp(connection?.tested_at)} {connection?.tested_model || ''}</small>
        {#if registry.test_usage?.cost_usd}
          <span>Тест · {registry.test_usage.input_tokens} входных, {registry.test_usage.output_tokens} выходных токенов · {registry.test_usage.cost_usd} USD</span>
        {/if}
      </form>
    </div>
    {#if connection && registry.revision > 0}
      <div class="admin-panel registry-card">
        <div class="registry-title">
          <h2>Где используется</h2>
          <Button type="button" variant="outline" disabled={busy} onclick={loadUsage}>Показать ключи Pi</Button>
        </div>
        {#each purposes as purpose}
          {@const assigned = registry.assignments?.find(item => item.purpose === purpose)}
          <div class="registry-title"><strong>{roles[purpose]}</strong>
            <span>{assigned ? (registry.connections?.find(item => item.provider === assigned.provider)?.name || assigned.provider) + ' / ' + assigned.model : 'Ручная настройка'}</span>
            {#if assigned?.provider === provider}<Button variant="outline" size="sm" disabled={busy} onclick={() => assign(purpose, null)}>Снять</Button>{/if}
          </div>
        {/each}
        {#if assigned.length}<small>Перед отключением подключения сними назначения или выбери замену в карточке другой модели.</small>{/if}
        {#if usage}
          {#each usage as item (item.key_id)}
            <p>{item.student} · {item.active ? 'активен' : 'остановлен'} · {item.key_id} · {item.models.join(', ')}</p>
          {:else}<p>Привязанных ключей Pi нет.</p>{/each}
        {/if}
      </div>
    {/if}

    {#if registry.catalog.length}
      <div class="admin-panel registry-card">
        <div class="registry-title"><h2>Модели OpenCode Go</h2><span class="admin-badge">Выбрано {selected.length} из {registry.catalog.length}</span></div>
        <input type="search" bind:value={query} aria-label="Поиск модели" placeholder="Поиск по названию или идентификатору" />
        {#if !registry.gateway_ready}<p class="admin-notice">Для выдачи моделей ученикам нужен Bifrost с шифрованием ключей провайдеров.</p>
        {:else if registry.credential_pending}<p class="admin-notice">Примени выбор моделей, чтобы передать сохранённый ключ в Bifrost.</p>{/if}
        <form class="registry-form" onsubmit={apply}>
          <div class="registry-models">
            {#each filtered as model (model.id)}
              <div class="registry-model">
                <label>
                  <input type="checkbox" value={model.id} checked={selected.includes(model.id)}
                    onchange={event => choose(model.id, event.currentTarget.checked)}
                    disabled={busy || !registry.gateway_ready || !ready || model.enabled === false || model.tools === false} />
                  <span><strong>{model.name}</strong><small>{model.id}{model.context ? ` · контекст ${model.context.toLocaleString('ru-RU')}` : ''}</small></span>
                </label>
                <Button type="button" variant="outline" size="sm" disabled={busy} onclick={() => editor = { ...model }}>Настроить</Button>
              </div>
            {/each}
          </div>
          <div class="registry-actions">
            <Button type="submit" disabled={busy || !registry.gateway_ready || !registry.vault_ready || !ready || (!selected.length && !registry.published_models.length)}>Применить в Bifrost</Button>
            {#if registry.published_models.length}<Button type="button" variant="outline" disabled={busy} onclick={() => selected = []}>Снять выделение со всех</Button>{/if}
          </div>
        </form>
        {#if editor}
          <form class="registry-form details" onsubmit={saveModel}>
            <div class="registry-title">
              <h3>{editor.id}</h3>
              <span>Инструменты · {editor.tools === true ? 'да' : editor.tools === false ? 'нет' : 'нет данных'}</span>
              <Button type="button" variant="outline" disabled={busy || !ready} onclick={() => testModel(editor!.id)}>Тестовый запрос</Button>
            </div>
            <div class="columns">
              <label class="admin-field">Отображаемое имя<input bind:value={editor.name} required maxlength="100" /></label>
              <label class="admin-toggle"><input type="checkbox" bind:checked={editor.enabled} /> Модель доступна</label>
              <label class="admin-field">Вход, USD за 1 млн токенов<input type="number" step="any" min="0" required bind:value={editor.input_price} /></label>
              <label class="admin-field">Выход, USD за 1 млн токенов<input type="number" step="any" min="0" required bind:value={editor.output_price} /></label>
            </div>
            <div><Button type="submit" disabled={busy}>Сохранить модель</Button></div>
            <div class="registry-title">
              <strong>Назначить</strong>
              {#each purposes as purpose}
                <Button type="button" variant="outline" disabled={busy || !ready || !editor.enabled || (purpose === 'admin' && (registry.admin_locked || editor.tools === false))} onclick={() => assign(purpose, editor!.id)}>{roles[purpose]}</Button>
              {/each}
            </div>
          </form>
        {/if}
      </div>
    {/if}
    {#if registry.configured_models.length}
      <div class="admin-panel registry-card">
        <h2>Модели из конфигурации сервера</h2>
        <ul>{#each registry.configured_models as model (model)}<li>{model}</li>{/each}</ul>
      </div>
    {/if}
  {:else if busy}<p class="admin-subtitle" role="status">Загружаю реестр…</p>
  {:else}<Button type="button" variant="outline" onclick={() => reload()}>Повторить загрузку</Button>{/if}
</section>

<style>
  .registry-card, .registry-form { display: grid; gap: 14px; min-width: 0; }
  .registry-title, .registry-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
  .registry-actions { align-items: end; }
  .registry-card h2, .registry-card h3, .registry-card ul, .registry-card p { margin: 0; }
  .columns { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 290px), 1fr)); gap: 12px; }
  .registry-models { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 290px), 1fr)); gap: 8px; max-height: 360px; overflow-y: auto; }
  .registry-model { display: flex; justify-content: space-between; align-items: center; gap: 10px; border: 1px solid var(--border); border-radius: 8px; padding: 10px; overflow-wrap: anywhere; }
  .registry-model label { display: flex; align-items: start; gap: 9px; }
  .registry-card small { display: block; color: var(--muted-foreground); }
  .details { border-top: 1px solid var(--border); padding-top: 16px; }
</style>
