<script lang="ts">
  import { onMount } from 'svelte';
  import { request, resetPassword, updateRole } from '../api';
  import Button from '../lib/components/ui/button/Button.svelte';
  import { dateTime, roleLabel } from '../lib/format';
  import { accountStatus, type AccountStatus } from '../lib/account';

  interface Account {
    id: string;
    username: string;
    role: string;
    created_at: string;
    last_login_at: string | null;
    status: AccountStatus;
    reason: string | null;
    key_status: 'pending' | 'revoked' | 'failed' | 'unconfigured' | null;
    local_enabled: boolean;
    has_password: boolean;
    forgejo_enabled: boolean;
    identity: { issuer: string; subject: string; remote_username: string } | null;
    approval: { id: number; username: string; expires_at: number } | null;
    sessions: { id: string; method: string; created_at: number; expires_at: number; current: boolean }[];
  }

  const methods: Record<string, string> = { forgejo: 'Forgejo', editor: 'VS Code', password: 'Пароль' };
  const revokeStatus = {
    pending: 'Доступ к Pi приостановлен. Ожидается ответ Bifrost.',
    revoked: 'Ключ Pi отозван. Для возобновления выдай доступ заново.',
    failed: 'Доступ в Cogito приостановлен. Bifrost не подтвердил отзыв ключа. Повтори попытку.',
    unconfigured: 'Доступ в Cogito приостановлен. Для проверки ключа подключи Bifrost.',
  };
  let { studentId, onChanged }: {
    studentId: string;
    onChanged?: (role: string, username: string) => void;
  } = $props();
  const path = $derived(`/admin/users/${encodeURIComponent(studentId)}`);
  let profile = $state<Account | null>(null);
  let username = $state('');
  let role = $state('');
  let newPassword = $state('');
  let externalName = $state('');
  let busy = $state(false);
  let error = $state('');
  let notice = $state('');
  let reason = $state('');
  let decision = $state<{
    label: string;
    description: string;
    action: (reason: string) => Promise<unknown>;
  } | null>(null);
  let confirmation: HTMLDialogElement;

  async function load() {
    const account = await request<Account>('GET', `${path}/account`);
    profile = account;
    username = account.username;
    role = account.role;
    newPassword = externalName = '';
  }

  async function run(action?: () => Promise<unknown>) {
    if (busy) return;
    busy = true;
    error = notice = '';
    try {
      if (action) await action();
      await load();
      if (action) {
        notice = 'Изменения сохранены.';
        onChanged?.(role, username);
      }
    } catch (e) {
      error = (e as Error).message;
    } finally { busy = false; }
  }

  function ask(label: string, description: string, action: (reason: string) => Promise<unknown>) {
    reason = '';
    decision = { label, description, action };
    confirmation.showModal();
  }

  function confirmAction(event: SubmitEvent) {
    event.preventDefault();
    const selected = decision;
    if (!selected || !reason.trim()) return;
    confirmation.close();
    void run(() => selected.action(reason.trim()));
  }

  function changeStatus(status: AccountStatus, label: string) {
    ask(label, status === 'active'
      ? 'Пользователь снова сможет войти. Ключ Pi нужно выдать отдельно.'
      : 'Сеансы будут завершены, ключ Pi отозван. Прогресс сохранится.',
    reason => request('PUT', `${path}/status`, { status, reason }));
  }

  function saveRole() {
    const impact = profile?.role === 'student' ? ' Ученик покинет группы, личные назначения курсов будут отозваны.'
      : profile?.role === 'mentor' ? ' Группы останутся без наставника.' : '';
    if (confirm(`Назначить роль «${roleLabel(role)}»? Сеансы будут завершены, ключ Pi отозван.${impact}`)) {
      void run(() => updateRole(studentId, role));
    }
  }

  function approveForgejo() {
    const name = externalName.trim();
    ask('Разрешить привязку Forgejo',
      `После входа через Forgejo пользователь ${name} получит доступ к этой учётной записи с ролью «${roleLabel(profile!.role)}». Разрешение действует 15 минут. Прежние сеансы и ключ Pi будут отозваны.`,
      reason => request('POST', `${path}/forgejo`, { username: name, reason }));
  }

  function reset() {
    if (confirm('Сменить пароль и завершить все сеансы пользователя?')) {
      const password = newPassword;
      newPassword = '';
      void run(() => resetPassword(studentId, password));
    }
  }

  function timestamp(value: number) { return dateTime(new Date(value * 1000).toISOString()); }
  onMount(() => { void run(); });
</script>

<section class="admin-panel account-panel" aria-label="Учётная запись">
  <div class="admin-section-head">
    <h2>Учётная запись</h2>
    <Button variant="outline" type="button" disabled={busy} onclick={() => run()}>Обновить профиль</Button>
  </div>
  {#if error}<div class="admin-notice error" role="alert">{error}</div>{/if}
  {#if notice}<div class="admin-notice" role="status">{notice}</div>{/if}
  {#if profile}
    <div class="account-meta">
      <span class="admin-badge" class:danger={profile.status === 'blocked'}>{accountStatus[profile.status]}</span>
      <span>ID {profile.id}</span>
      <span>Создана {dateTime(profile.created_at)}</span>
      {#if profile.last_login_at}<span>Последний вход {dateTime(profile.last_login_at)}</span>{/if}
    </div>
    <fieldset disabled={busy}>
      <div class="form-grid">
        <form onsubmit={event => { event.preventDefault(); void run(() => request('PUT', `${path}/username`, { username: username.trim() })); }}>
          <label class="admin-field">Логин Cogito<input bind:value={username} required maxlength="255" autocomplete="off" /></label>
          <Button type="submit" variant="outline" disabled={!username.trim() || username.trim() === profile.username}>Сохранить логин</Button>
        </form>
        <form onsubmit={event => { event.preventDefault(); saveRole(); }}>
          <label class="admin-field">Роль пользователя
            <select bind:value={role}>
              <option value="student">Ученик</option><option value="mentor">Наставник</option><option value="admin">Администратор</option>
            </select>
          </label>
          <Button type="submit" variant="outline" disabled={profile.role === role}>Сменить роль</Button>
        </form>
      </div>
      {#if profile.status !== 'active' && profile.reason}<p class="admin-subtitle">{profile.reason}</p>{/if}
      <div class="actions">
        {#if profile.status !== 'active'}<Button type="button" onclick={() => changeStatus('active', 'Восстановить доступ')}>Восстановить доступ</Button>{/if}
        {#if profile.status === 'active'}<Button type="button" variant="outline" onclick={() => changeStatus('blocked', 'Заблокировать')}>Заблокировать</Button>{/if}
        {#if profile.status !== 'archived'}<Button type="button" variant="outline" onclick={() => changeStatus('archived', 'Архивировать')}>Архивировать</Button>{/if}
      </div>

      <details>
        <summary>Способы входа{profile.identity ? ` · Forgejo @${profile.identity.remote_username}` : ''}</summary>
        <div class="detail-body">
          {#if profile.forgejo_enabled}
            {#if profile.identity}
              <p>{profile.identity.issuer} · @{profile.identity.remote_username} · ID {profile.identity.subject}</p>
            {/if}
            {#if profile.approval}
              {@const approval = profile.approval}
              <div class="actions">
                <span>Ожидается вход @{approval.username} до {timestamp(approval.expires_at)}</span>
                <Button type="button" variant="outline" onclick={() => run(() => request('DELETE', `${path}/forgejo/approvals/${approval.id}`))}>Отменить привязку</Button>
              </div>
            {:else if profile.status === 'active'}
              <form onsubmit={event => { event.preventDefault(); approveForgejo(); }}>
                <label class="admin-field">Точный логин Forgejo<input bind:value={externalName} pattern="[!-~]+" required maxlength="255" autocomplete="off" /></label>
                <Button type="submit" variant="outline">{profile.identity ? 'Сменить привязку' : 'Привязать Forgejo'}</Button>
              </form>
            {/if}
            {#if profile.local_enabled && profile.has_password && profile.identity}
              <div><Button type="button" variant="outline" onclick={() => ask('Отвязать Forgejo', 'Вход останется доступен по паролю. Текущие сеансы и ключ Pi будут отозваны.', reason => request('POST', `${path}/forgejo/unlink`, { reason }))}>Отвязать Forgejo</Button></div>
            {/if}
          {/if}
          {#if profile.local_enabled}
            <form onsubmit={event => { event.preventDefault(); reset(); }}>
              <label class="admin-field">Новый пароль Cogito<input type="password" bind:value={newPassword} required autocomplete="new-password" /></label>
              <Button type="submit" variant="outline">Сменить пароль</Button>
            </form>
          {/if}
        </div>
      </details>

      <details>
        <summary>Сеансы Cogito · {profile.sessions.length}</summary>
        <div class="detail-body">
          {#each profile.sessions as session (session.id)}
            <div class="session">
              <span>{methods[session.method] ?? session.method}{session.current ? ' · текущий' : ''}<small>{timestamp(session.created_at)} — {timestamp(session.expires_at)}</small></span>
              <Button type="button" variant="outline" size="sm" onclick={() => ask('Завершить сеанс', 'Пользователю понадобится войти повторно.', reason => request('POST', `${path}/sessions/${session.id}/revoke`, { reason }))}>Завершить</Button>
            </div>
          {/each}
          <div><Button type="button" variant="outline" onclick={() => ask('Завершить все сеансы', 'Потребуется новый вход в кабинет, админку и редактор. Старые сеансы, отсутствующие в списке, тоже будут отозваны.', reason => request('POST', `${path}/sessions/revoke`, { reason }))}>Завершить все сеансы</Button></div>
        </div>
      </details>

      {#if profile.key_status}
        <p class="admin-notice" class:error={profile.key_status === 'failed'} role="status">{revokeStatus[profile.key_status]}</p>
      {/if}
      {#if profile.key_status !== 'revoked' && (profile.role === 'student' || profile.key_status)}
        <div><Button type="button" variant="outline" onclick={() => ask('Отозвать ключ Pi', 'Доступ будет приостановлен. Для возобновления нужно повторно выдать доступ.', reason => request('POST', `${path}/key/revoke`, { reason }))}>
          {profile.key_status ? 'Повторить отзыв ключа Pi' : 'Отозвать ключ Pi'}
        </Button></div>
      {/if}
    </fieldset>
  {:else if busy}<p role="status">Загружаю профиль…</p>{/if}
</section>

<dialog bind:this={confirmation} aria-labelledby="account-confirm-title">
  {#if decision}
    <form class="confirm" onsubmit={confirmAction}>
      <h3 id="account-confirm-title">{decision.label}</h3>
      <p>{decision.description}</p>
      <label class="admin-field">Причина<textarea rows="3" maxlength="500" required bind:value={reason}></textarea></label>
      <div class="actions">
        <Button type="button" variant="outline" onclick={() => confirmation.close()}>Отмена</Button>
        <Button type="submit" disabled={!reason.trim()}>{decision.label}</Button>
      </div>
    </form>
  {/if}
</dialog>

<style>
  .account-panel, fieldset, .detail-body, .confirm { display: grid; min-width: 0; gap: 16px; }
  fieldset { padding: 0; margin: 0; border: 0; }
  .account-meta, .actions, .session { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 14px; }
  .account-meta, small { color: var(--muted-foreground); font-size: 12px; }
  small { display: block; margin-top: 3px; }
  .form-grid { display: grid; gap: 14px; grid-template-columns: repeat(auto-fit, minmax(min(100%, 335px), 1fr)); }
  form:not(.confirm) { display: flex; align-items: end; gap: 8px; flex-wrap: wrap; }
  form:not(.confirm) label { flex: 1 1 180px; }
  .session { justify-content: space-between; }
  details { border-top: 1px solid var(--border); padding-top: 15px; }
  summary { cursor: pointer; font-weight: 500; }
  .detail-body { margin-top: 16px; }
  .account-panel, dialog { overflow-wrap: anywhere; }
  h2, h3, p { margin: 0; }
  dialog { width: min(440px, 94vw); margin: auto; padding: 24px; border-radius: 12px; border: 1px solid var(--border); background: var(--card); color: var(--foreground); }
  dialog::backdrop { background: rgb(15 23 42 / 40%); }
</style>
