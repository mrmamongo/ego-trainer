<script lang="ts">
  import { onMount } from 'svelte';
  import { request, studentAgentBehavior, type AgentBehavior } from '../api';
  import Button from '../lib/components/ui/button/Button.svelte';
  import PolicyFields from './PolicyFields.svelte';

  let { studentId }: { studentId: string } = $props();
  type Policy = { policy: AgentBehavior; profiles: string[]; personal: boolean };
  let state = $state<Policy | null>(null);
  let error = $state('');
  let notice = $state('');
  let busy = $state(false);
  async function change(method: 'GET' | 'PUT' | 'DELETE') {
    if (busy) return;
    if (method === 'DELETE' && !confirm('Заменить личные настройки правилами групп?')) return;
    busy = true;
    error = notice = '';
    try {
      if (method === 'PUT' && state) {
        state.policy = await studentAgentBehavior(studentId, state.policy);
        state.personal = true;
        notice = 'Настройки агента сохранены.';
      } else {
        state = await request<Policy>(method, '/admin/learning/students/' + encodeURIComponent(studentId) + '/policy');
      }
    } catch (e) { error = (e as Error).message; }
    finally { busy = false; }
  }
  onMount(() => { void change('GET'); });
</script>
<section class="admin-panel admin-stack">
  <h3>Поведение агента в Cogito</h3>
  {#if error}<p class="admin-notice error" role="alert">{error}</p>{/if}
  {#if notice}<p class="admin-notice success" role="status">{notice}</p>{/if}
  {#if state}
    <div class="admin-subtitle">
      {state.personal ? 'Личные настройки' : state.profiles.length ? 'Настройки из групп' : 'Стандартные настройки'}
      {#if state.profiles.length} · Профили групп — {state.profiles.join(', ')}{/if}
    </div>
    <fieldset class="admin-stack" disabled={busy}>
      <PolicyFields bind:policy={state.policy} />
      <div class="actions">
        <Button type="button" onclick={() => change('PUT')}>Сохранить поведение</Button>
        {#if state.personal}<Button type="button" variant="outline" onclick={() => change('DELETE')}>Сбросить личные настройки</Button>{/if}
      </div>
      <small class="admin-subtitle">Правила применяет Cogito для VS Code с версии 0.2.18. Все правки требуют подтверждения.</small>
    </fieldset>
  {:else if !busy}<Button variant="outline" onclick={() => change('GET')}>Повторить</Button>{/if}
</section>
<style>
  fieldset { margin: 0; padding: 0; border: 0; min-width: 0; }
  .actions { display: flex; flex-wrap: wrap; gap: 8px; }
</style>
