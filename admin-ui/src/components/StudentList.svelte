<script lang="ts">
  import { onMount } from 'svelte';
  import Button from '../lib/components/ui/button/Button.svelte';
  import Icon from '../lib/Icon.svelte';
  import { relativeTime, dateTime, roleLabel } from '../lib/format';
  import { listStudents, request, createUser, authProviders, type StudentSummary } from '../api';
  import { accountStatus, type AccountStatus } from '../lib/account';

  type AccountSummary = StudentSummary & {
    status?: AccountStatus;
    key_status?: string;
    tasks_defense?: number;
    last_login_at?: string | null;
  };

  let { onSelect, userRole }: {
    onSelect: (studentId: string, username: string, role: string) => void;
    userRole: string;
  } = $props();

  let students = $state<AccountSummary[]>([]);
  let loading = $state(true);
  let saving = $state(false);
  let error = $state('');
  let actionError = $state('');
  let showForm = $state(false);
  let localAuthEnabled = $state(false);
  let search = $state('');
  let role = $state('');
  let status = $state('');
  let page = $state(1);
  const pageSize = 25;
  const isAdmin = $derived(userRole === 'admin');
  const filtered = $derived.by(() => {
    const needle = search.trim().toLocaleLowerCase();
    return students.filter(student =>
      (!role || student.role === role)
      && (!status || (student.status ?? 'active') === status)
      && (!needle || student.username.toLocaleLowerCase().includes(needle)
        || student.student_id.toLocaleLowerCase().includes(needle)),
    );
  });
  const pageCount = $derived(Math.max(1, Math.ceil(filtered.length / pageSize)));
  const visible = $derived(filtered.slice((page - 1) * pageSize, page * pageSize));

  async function load() {
    loading = true;
    error = '';
    try {
      students = isAdmin ? await request<AccountSummary[]>('GET', '/admin/users') : await listStudents();
      page = 1;
    } catch (e) {
      error = (e as Error).message;
    } finally { loading = false; }
  }

  async function handleCreate(e: SubmitEvent) {
    e.preventDefault();
    const form = e.currentTarget as HTMLFormElement;
    const fd = new FormData(form);
    const username = String(fd.get('username')).trim();
    if (!username || saving) return;
    saving = true;
    actionError = '';
    try {
      await createUser(username, String(fd.get('password')), String(fd.get('role')));
      form.reset();
      showForm = false;
      resetFilters();
      await load();
    } catch (e) {
      actionError = (e as Error).message;
    } finally { saving = false; }
  }

  function resetFilters() {
    search = '';
    role = '';
    status = '';
    page = 1;
  }

  onMount(() => {
    void load();
    if (isAdmin) void authProviders().then(value => localAuthEnabled = value.local).catch(() => {});
  });
</script>

<section class="admin-stack">
  <div class="admin-section-head">
    <h2>{isAdmin ? 'Все пользователи' : 'Мои ученики'}</h2>
    <div class="admin-actions">
      <Button variant="outline" onclick={load} disabled={loading || saving}><Icon name="refresh" size={15} />Обновить</Button>
      {#if isAdmin && localAuthEnabled}
        <Button variant={showForm ? 'outline' : 'default'} disabled={saving} onclick={() => { showForm = !showForm; actionError = ''; }}>
          <Icon name="plus" size={16} />{showForm ? 'Отменить' : 'Добавить пользователя'}
        </Button>
      {/if}
    </div>
  </div>
  {#if actionError}<p class="admin-notice error" role="alert">{actionError}</p>{/if}
  {#if isAdmin && localAuthEnabled && showForm}
    <form class="create-form admin-panel" onsubmit={handleCreate}>
      <label class="admin-field">Логин<input name="username" autocomplete="off" maxlength="255" required /></label>
      <label class="admin-field">Пароль<input name="password" type="password" autocomplete="new-password" required /></label>
      <label class="admin-field">Роль
        <select name="role"><option value="student">Ученик</option><option value="mentor">Наставник</option><option value="admin">Администратор</option></select>
      </label>
      <Button type="submit" disabled={saving}>Создать</Button>
    </form>
  {/if}
  {#if loading}<div class="admin-state" role="status">Загружаю пользователей…</div>
  {:else if error}<div class="admin-notice error" role="alert">{error}</div><div><Button variant="outline" onclick={load}>Повторить загрузку</Button></div>
  {:else if !students.length}<div class="admin-state">{isAdmin ? 'Пользователей пока нет' : 'В твоих группах пока нет учеников'}</div>
  {:else}
    <div class="list-toolbar">
      <label class="admin-field search-field">Поиск пользователей
        <input type="search" bind:value={search} oninput={() => { page = 1; }} placeholder="Логин или ID пользователя" />
      </label>
      {#if isAdmin}
        <label class="admin-field">Роль
          <select bind:value={role} onchange={() => { page = 1; }}>
            <option value="">Все роли</option><option value="student">Ученики</option>
            <option value="mentor">Наставники</option><option value="admin">Администраторы</option>
          </select>
        </label>
        <label class="admin-field">Состояние
          <select bind:value={status} onchange={() => { page = 1; }}>
            <option value="">Все состояния</option><option value="active">Активные</option>
            <option value="blocked">Заблокированные</option><option value="archived">В архиве</option>
          </select>
        </label>
      {/if}
      <span class="result-count" role="status">Найдено {filtered.length} из {students.length}</span>
    </div>
    {#if !filtered.length}
      <div class="admin-state">По запросу ничего не нашлось.<div class="empty-action"><Button variant="outline" size="sm" onclick={resetFilters}>Сбросить фильтры</Button></div></div>
    {:else}
      <div class="admin-table-wrap">
        <table class="admin-table">
          <thead>
            <tr>
              <th>Пользователь</th>
              {#if isAdmin}<th>Роль</th><th>Состояние</th>{/if}
              <th class="num">Задач</th><th class="num">Зачтено</th><th class="num">На защите</th>
              <th class="num">Частично</th><th class="num">Не пройдено</th><th>Активность</th>
            </tr>
          </thead>
          <tbody>
            {#each visible as student (student.student_id)}
              <tr>
                <td>
                  <button class="user-link" onclick={() => onSelect(student.student_id, student.username, student.role)}>
                    <span class="avatar" aria-hidden="true">{student.username.slice(0, 1).toLocaleUpperCase()}</span>
                    <span>{student.username}</span>
                  </button>
                </td>
                {#if isAdmin}
                  <td>{roleLabel(student.role)}</td>
                  <td>
                    <span class="admin-badge" class:danger={student.status === 'blocked'}>{accountStatus[student.status ?? 'active']}</span>
                    {#if student.key_status === 'failed' || student.key_status === 'pending'}
                      <small class="failed">Проверь отзыв ключа Pi</small>
                    {/if}
                  </td>
                {/if}
                <td class="num">{student.tasks_total}</td>
                <td class="num" class:passed={student.tasks_passed > 0}>{student.tasks_passed}</td>
                <td class="num" class:partial={Boolean(student.tasks_defense)}>{student.tasks_defense ?? 0}</td>
                <td class="num" class:partial={student.tasks_partial > 0}>{student.tasks_partial}</td>
                <td class="num" class:failed={student.tasks_failed > 0}>{student.tasks_failed}</td>
                <td class="activity" title={dateTime(student.last_activity ?? student.last_login_at ?? null)}>
                  {relativeTime(student.last_activity ?? student.last_login_at ?? null)}
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
      {#if pageCount > 1}
        <nav class="pagination" aria-label="Страницы списка пользователей">
          <Button variant="outline" size="sm" onclick={() => page--} disabled={page === 1}>Назад</Button>
          <span>Страница {page} из {pageCount}</span>
          <Button variant="outline" size="sm" onclick={() => page++} disabled={page === pageCount}>Далее</Button>
        </nav>
      {/if}
    {/if}
  {/if}
</section>

<style>
  .create-form { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) 170px auto; align-items: end; gap: 16px; }
  .list-toolbar { display: flex; flex-wrap: wrap; align-items: end; gap: 14px; }
  .search-field { flex: 1 1 225px; }
  .result-count { margin-left: auto; padding-bottom: 10px; color: var(--muted-foreground); font-size: 12px; }
  table { min-width: 760px; }
  .user-link { display: flex; align-items: center; gap: 10px; border: 0; padding: 0; background: transparent; text-align: left; font-weight: 500; }
  .user-link:hover { color: var(--ring); }
  .avatar { width: 34px; height: 34px; flex-shrink: 0; display: grid; place-items: center; border: 1px solid var(--border); border-radius: 50%; background: var(--secondary); color: var(--muted-foreground); font-size: 12px; }
  .activity { color: var(--muted-foreground); font-size: 12px; white-space: nowrap; }
  .passed { color: var(--success); }
  .partial { color: var(--warning); }
  .failed { color: var(--destructive); }
  small { display: block; margin-top: 4px; }
  .pagination { display: flex; justify-content: flex-end; align-items: center; gap: 14px; color: var(--muted-foreground); font-size: 12px; }
  .empty-action { margin-top: 16px; }
  @media (max-width: 1050px) { .create-form { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  @media (max-width: 600px) {
    .create-form { grid-template-columns: 1fr; }
    .list-toolbar { align-items: stretch; flex-direction: column; gap: 10px; }
    .search-field { flex-basis: auto; }
    .pagination { justify-content: center; }
  }
</style>
