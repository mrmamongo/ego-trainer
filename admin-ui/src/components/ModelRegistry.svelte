<script lang="ts">
  import { onMount } from 'svelte';
  import { applyOpenCodeGoModels, getModelRegistry, refreshOpenCodeGo, type ModelRegistrySnapshot } from '../api';
  import Button from '../lib/components/ui/button/Button.svelte';

  let registry = $state<ModelRegistrySnapshot | null>(null);
  let selected = $state<string[]>([]);
  let credential = $state('');
  let busy = $state(false);
  let error = $state('');
  let notice = $state('');

  async function update(action: () => Promise<ModelRegistrySnapshot>, success = '') {
    if (busy) return;
    busy = true;
    error = notice = '';
    try {
      registry = await action();
      selected = registry.published_models.filter(id => registry?.catalog.some(model => model.id === id));
      notice = success;
    } catch (cause) {
      error = (cause as Error).message;
    } finally {
      busy = false;
    }
  }

  function refresh(event: SubmitEvent) {
    event.preventDefault();
    if (!registry) return;
    const revision = registry.revision;
    const key = credential.trim() || undefined;
    credential = '';
    void update(() => refreshOpenCodeGo(revision, key), 'Каталог обновлён.');
  }

  function apply(event: SubmitEvent) {
    event.preventDefault();
    if (!registry || !selected.length) return;
    const revision = registry.revision;
    const models = [...selected];
    void update(() => applyOpenCodeGoModels(revision, models), 'Модели доступны для выдачи ученикам.');
  }

  onMount(() => { void update(getModelRegistry); });
</script>

<section class="admin-stack">
  {#if error}<p class="admin-notice error" role="alert">{error}</p>{/if}
  {#if notice}<p class="admin-notice" role="status">{notice}</p>{/if}
  <div class="admin-panel registry-card">
    <div class="registry-title">
      <h2>OpenCode Go</h2>
      {#if registry}<span class="admin-badge">{registry.credential_saved ? 'Ключ сохранён' : 'Ключ не задан'}</span>{/if}
    </div>
    {#if registry}
      <form class="registry-form" onsubmit={refresh}>
        <label class="admin-field">Ключ сервисного аккаунта OpenCode Go
          <input type="password" autocomplete="new-password" maxlength="4096" bind:value={credential}
            placeholder={registry.credential_saved ? 'Оставь пустым, чтобы использовать сохранённый ключ' : 'Ключ из OpenCode Console'}
            disabled={busy || !registry.vault_ready} required={!registry.credential_saved} />
        </label>
        {#if !registry.vault_ready}<p class="admin-notice">Хранилище ждёт ключ шифрования настроек сервера.</p>{/if}
        <div class="registry-actions">
          <Button type="submit" disabled={busy || !registry.vault_ready}>
            {credential ? 'Проверить ключ и загрузить модели' : 'Обновить каталог'}
          </Button>
          <Button type="button" variant="outline" disabled={busy} onclick={() => update(getModelRegistry)}>Перечитать</Button>
        </div>
      </form>
    {:else if busy}<p class="admin-subtitle" role="status">Загружаю реестр…</p>
    {:else}<Button type="button" variant="outline" onclick={() => update(getModelRegistry)}>Повторить загрузку</Button>{/if}
  </div>

  {#if registry?.catalog.length}
    <form class="admin-panel registry-card" onsubmit={apply}>
      <div class="registry-title"><h2>Модели OpenCode Go</h2><span class="admin-badge">Выбрано {selected.length} из {registry.catalog.length}</span></div>
      {#if !registry.gateway_ready}<p class="admin-notice">Для выдачи моделей ученикам нужен Bifrost с шифрованием ключей провайдеров.</p>
      {:else if registry.credential_pending}<p class="admin-notice">Примени выбор моделей, чтобы передать сохранённый ключ в Bifrost.</p>{/if}
      <div class="registry-models">
        {#each registry.catalog as model (model.id)}
          <label class="registry-model">
            <input type="checkbox" value={model.id} bind:group={selected} disabled={busy || !registry.gateway_ready} />
            <span><strong>{model.name}</strong><small>{model.id}{model.context ? ` · контекст ${model.context.toLocaleString('ru-RU')}` : ''}</small></span>
          </label>
        {/each}
      </div>
      <div><Button type="submit" disabled={busy || !registry.gateway_ready || !registry.vault_ready || !selected.length}>Применить в Bifrost</Button></div>
    </form>
  {/if}

  {#if registry?.configured_models.length}
    <div class="admin-panel registry-card">
      <h2>Модели из конфигурации сервера</h2>
      <ul>{#each registry.configured_models as model (model)}<li>{model}</li>{/each}</ul>
    </div>
  {/if}
</section>

<style>
  .registry-card, .registry-form { display: grid; gap: 14px; }
  .registry-title, .registry-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
  .registry-card h2, .registry-card ul { margin: 0; }
  .registry-models { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 230px), 1fr)); gap: 8px; }
  .registry-model { display: flex; gap: 10px; align-items: start; border: 1px solid var(--border); border-radius: 8px; padding: 10px; overflow-wrap: anywhere; }
  .registry-model small { display: block; color: var(--muted-foreground); }
</style>
