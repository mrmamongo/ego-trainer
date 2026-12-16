<script lang="ts">
  import { onMount } from 'svelte';
  import { request, type AgentBehavior } from '../api';
  import Button from '../lib/components/ui/button/Button.svelte';
  import PolicyFields from './PolicyFields.svelte';

  let { admin, studentId = '' }: { admin: boolean; studentId?: string } = $props();
  type Entry = { id: string; name: string };
  type User = { id: string; username: string; role: string };
  type Course = Entry & { revision: number; description: string; position: number; restricted: boolean; archived: boolean };
  type Project = Entry & { course_id: string };
  type Group = Entry & { mentor_id: string | null; profile_id: string | null; members: string[]; archived: boolean; revision: number };
  type Profile = Entry & { policy: AgentBehavior; revision: number };
  type Grant = {
    id: string; revision: number; student_id: string | null; group_id: string | null;
    course_id: string; project_id: string | null; folder_id: string | null;
    starts: string | null; ends: string | null; revoked: boolean;
  };
  type Data = {
    courses: Course[]; projects: Project[]; groups: Group[]; grants: Grant[]; people: User[];
    challenges: (Entry & { project_id: string })[]; profiles: Profile[];
  };
  const defaults: AgentBehavior = {
    instructions: '', allow_edits: true, require_read_approval: false, allow_skills: true, allow_docs_mcp: true,
  };
  let data = $state<Data>();
  let busy = $state(false);
  let error = $state('');
  let message = $state('');
  let selected = $state('courses');
  const section = $derived(studentId ? 'grants' : selected);
  let course = $state<Course>();
  let group = $state<Group>();
  let profile = $state<Profile>();
  let grant = $state<Grant>();
  let transfer = $state('');
  let memberQuery = $state('');
  const students = $derived(data?.people.filter(p => p.role === 'student') || []);
  function title(rows: Entry[], id: string | null) { return rows.find(row => row.id === id)?.name || id; }
  function login(id: string | null) { return data?.people.find(row => row.id === id)?.username || id; }
  function closeForm() {
    course = undefined; group = undefined; profile = undefined; grant = undefined;
    transfer = memberQuery = '';
  }
  async function load() { data = await request<Data>('GET', '/admin/learning'); }
  async function refresh() {
    error = message = '';
    try { await load(); closeForm(); }
    catch (e) { error = (e as Error).message; }
  }
  async function save(resource: string, value: object) {
    if (busy || !admin) return;
    busy = true;
    error = message = '';
    try {
      await request('PUT', '/admin/learning/' + resource, value);
      closeForm();
      message = 'Изменения сохранены.';
      await load();
    } catch (e) { error = (e as Error).message; }
    finally { busy = false; }
  }
  function saveGroup(item: Group) {
    const old = data?.groups.find(row => row.id === item.id)?.members || [];
    const added = item.members.filter(id => !old.includes(id)).map(login);
    const removed = old.filter(id => !item.members.includes(id)).map(login);
    const changes = [
      added.length ? 'Добавить — ' + added.join(', ') : '',
      removed.length ? 'Исключить — ' + removed.join(', ') : '',
      transfer ? 'Перевести добавленных из группы «' + title(data!.groups, transfer) + '»' : '',
      item.archived ? 'Завершить групповые назначения для всех участников' : '',
    ].filter(Boolean);
    if (!changes.length || confirm(changes.join('\n') + '\nСохранить группу?')) {
      void save('groups', { ...item, id: item.id || null, transfer_from: transfer || null });
    }
  }
  function newGrant() {
    grant = { id: '', revision: 0, student_id: studentId || null, group_id: null,
      course_id: data?.courses[0]?.id || '', project_id: null, folder_id: null,
      starts: null, ends: null, revoked: false };
  }
  function grantStatus(row: Grant) {
    const today = new Date().toISOString().slice(0, 10);
    if (row.revoked) return 'Отозвано';
    if (row.group_id && data?.groups.find(g => g.id === row.group_id)?.archived) return 'Группа завершена';
    if (data?.courses.find(c => c.id === row.course_id)?.archived) return 'Курс в архиве';
    if (row.starts && row.starts > today) return 'Запланировано';
    if (row.ends && row.ends < today) return 'Истекло';
    return 'Действует';
  }
  onMount(() => { void refresh(); });
</script>

<section class="admin-stack">
  <div class="admin-section-head">
    {#if studentId}<h2>Курсы и группы</h2>
    {:else}
      <div class="actions">
        {#each Object.entries({courses:'Курсы', groups:'Группы', grants:'Назначения', profiles:'Профили Pi'}) as [id, label]}
          {#if admin || id !== 'profiles'}
            <Button variant={section === id ? 'default' : 'outline'} disabled={busy} onclick={() => {selected = id; closeForm(); error = message = '';}}>{label}</Button>
          {/if}
        {/each}
      </div>
    {/if}
    <Button variant="outline" disabled={busy} onclick={refresh}>Обновить</Button>
  </div>
  {#if error}<div class="admin-notice error" role="alert">{error}</div>{/if}
  {#if message}<div class="admin-notice success" role="status">{message}</div>{/if}
  {#if data}
    <fieldset class="admin-stack" disabled={busy}>
      {#if section === 'courses'}
        {#if course && admin}
          <form class="admin-panel admin-stack" onsubmit={event => {
            event.preventDefault();
            if (course) void save('courses', {...course, id:course.id || null});
          }}>
            <h2>{course.id ? 'Изменить курс' : 'Новый курс'}</h2>
            <div class="grid-fields">
              <label class="admin-field">Название курса<input bind:value={course.name} maxlength="100" required /></label>
              <label class="admin-field">Порядок<input type="number" min="0" max="9999" bind:value={course.position} required /></label>
            </div>
            <label class="admin-field">Описание<textarea rows="2" bind:value={course.description} maxlength="1000"></textarea></label>
            <label class="admin-toggle"><input type="checkbox" bind:checked={course.restricted} /> Доступ только по назначению</label>
            <label class="admin-toggle"><input type="checkbox" bind:checked={course.archived} /> Архивировать курс</label>
            <p class="admin-subtitle">Проектов в этом курсе — {data.projects.filter(p => p.course_id === course?.id).length}. История учеников сохраняется.</p>
            <div class="actions"><Button type="submit">Сохранить курс</Button><Button type="button" variant="outline" onclick={closeForm}>Отмена</Button></div>
          </form>
        {:else if admin}
          <div><Button onclick={() => course = {id:'', revision:0, name:'', description:'', restricted:false, archived:false, position:data!.courses.length+1}}>Добавить курс</Button></div>
        {/if}
        {#each data.courses as item (item.id)}
          <section class="admin-panel admin-stack">
            <div class="admin-section-head">
              <h2>{item.name}</h2>
              <div class="actions">
                <span class="admin-badge">{item.archived ? 'Архив' : item.restricted ? 'По назначению' : 'Всем ученикам'}</span>
                {#if admin}<Button size="sm" variant="outline" onclick={() => course = {...item}}>Изменить</Button>{/if}
              </div>
            </div>
            {#if item.description}<p class="admin-subtitle">{item.description}</p>{/if}
            {#each data.projects.filter(p => p.course_id === item.id) as project (project.id)}
              <div class="item"><span>{project.name}</span>
                {#if admin}
                  <label class="admin-field"><select aria-label={'Курс проекта ' + project.name} value={item.id} onchange={event => {
                    const destination = event.currentTarget.value;
                    event.currentTarget.value = item.id;
                    if (confirm('Перенести «' + project.name + '» в «' + title(data!.courses, destination) + '»? Доступ к проекту будет определять новый курс. Назначенные челленджи переедут вместе с проектом.')) {
                      void save('placement', {project_id: project.id, course_id: destination, previous_course_id: item.id});
                    }
                  }}>{#each data.courses as option}<option value={option.id}>{option.name}</option>{/each}</select></label>
                {/if}
              </div>
            {:else}<p class="admin-subtitle">Пока нет проектов. Выбери этот курс у нужного проекта в списке.</p>{/each}
          </section>
        {/each}
      {:else if section === 'groups'}
        {#if admin && !group}<div><Button onclick={() => group = {id:'',revision:0, name:'', members:[], mentor_id:null,profile_id:null,archived:false}}>Создать группу</Button></div>{/if}
        {#if admin && group}
          <form class="admin-panel admin-stack" onsubmit={event => {event.preventDefault(); if (group) saveGroup(group);}}>
            <div class="grid-fields">
              <label class="admin-field">Название группы<input bind:value={group.name} maxlength="100" required /></label>
              <label class="admin-field">Наставник<select bind:value={group.mentor_id}><option value={null}>Не назначен</option>
                {#each data.people.filter(p=>p.role === 'mentor') as person}<option value={person.id}>{person.username}</option>{/each}
              </select></label>
              <label class="admin-field">Профиль Pi<select bind:value={group.profile_id}><option value={null}>Без профиля</option>
                {#each data.profiles as option}<option value={option.id}>{option.name}</option>{/each}
              </select></label>
              <label class="admin-field">Перевести новых участников из<select bind:value={transfer}><option value="">Добавить без перевода</option>
                {#each data.groups.filter(g=>g.id !== group?.id) as option}<option value={option.id}>{option.name}</option>{/each}
              </select></label>
            </div>
            <label class="admin-field">Ученики · выбрано {group.members.length}<input type="search" bind:value={memberQuery} placeholder="Поиск по логину" /></label>
            <div class="members">
              {#each students.filter(p => p.username.toLowerCase().includes(memberQuery.toLowerCase())) as student (student.id)}
                <label class="admin-toggle"><input type="checkbox" checked={group.members.includes(student.id)} onchange={event => {
                  if (group) group.members = event.currentTarget.checked ? [...group.members, student.id] : group.members.filter(id=> id!==student.id);
                }} />{student.username}</label>
              {/each}
            </div>
            <label class="admin-toggle"><input type="checkbox" bind:checked={group.archived} /> Завершить группу</label>
            <div class="actions"><Button type="submit">Сохранить группу</Button><Button type="button" variant="outline" onclick={closeForm}>Отмена</Button></div>
          </form>
        {/if}
        {#each data.groups as item (item.id)}
          <div class="admin-panel">
            <div class="admin-section-head"><h3>{item.name}{item.archived ? ' · завершена' : ''}</h3>
              {#if admin}<Button variant="outline" onclick={() => {group = {...item, members:[...item.members]}; transfer = memberQuery = '';}}>Изменить</Button>{/if}
            </div>
            <p class="admin-subtitle">Наставник — {login(item.mentor_id) || 'не назначен'} · Учеников — {item.members.length}</p>
            <p>{item.members.map(login).join(', ')}</p>
            {#if admin && item.profile_id}<p class="admin-subtitle">Профиль Pi — {title(data.profiles, item.profile_id)}</p>{/if}
          </div>
        {:else}<p class="admin-state">Пока нет групп.</p>{/each}
      {:else if section === 'grants'}
        {#if studentId}<p>Группы — {data.groups.filter(g=>g.members.includes(studentId) && !g.archived).map(g=>g.name).join(', ') || 'нет'}</p>{/if}
        {#if admin && !grant}<div><Button onclick={newGrant}>Назначить курс или челлендж</Button></div>{/if}
        {#if admin && grant}
          <form class="admin-panel admin-stack" onsubmit={event => {
            event.preventDefault();
            if (grant) void save('grants',{...grant, id:grant.id || null, starts:grant.starts || null, ends:grant.ends || null});
          }}>
            <div class="grid-fields">
              <label class="admin-field">Получатель<select required value={grant.group_id ? 'g.'+grant.group_id : grant.student_id ? 's.'+grant.student_id : ''} disabled={!!studentId} onchange={event => {
                if (!grant) return;
                const id = event.currentTarget.value;
                grant.student_id = id.startsWith('s.') ? id.slice(2) : null;
                grant.group_id = id.startsWith('g.') ? id.slice(2) : null;
              }}>
                <option value="">Выбери группу или ученика</option>
                {#each data.groups as g}<option value={'g.'+g.id}>Группа · {g.name}</option>{/each}
                {#each students as s}<option value={'s.'+s.id}>{s.username}</option>{/each}
              </select></label>
              <label class="admin-field">Курс<select bind:value={grant.course_id} onchange={() => { if(grant) grant.folder_id = grant.project_id = null; }}>
                {#each data.courses as c}<option value={c.id}>{c.name}</option>{/each}
              </select></label>
              <label class="admin-field">Материал<select value={JSON.stringify([grant.project_id,grant.folder_id])} onchange={event => {
                if (grant) [grant.project_id, grant.folder_id] = JSON.parse(event.currentTarget.value);
              }}>
                <option value="[null,null]">Весь курс</option>
                {#each data.challenges.filter(f => data?.projects.some(p=>p.id === f.project_id && p.course_id === grant?.course_id)) as item}
                  <option value={JSON.stringify([item.project_id,item.id])}>{item.name}</option>
                {/each}
              </select></label>
              <label class="admin-field">С даты, UTC<input type="date" bind:value={grant.starts} /></label>
              <label class="admin-field">По дату включительно, UTC<input type="date" bind:value={grant.ends} /></label>
            </div>
            {#if !data.courses.find(c=>c.id === grant?.course_id)?.restricted}<p class="admin-notice">Курс открыт всем. Для ограничения доступа включи «Доступ только по назначению» в настройках курса.</p>{/if}
            <div class="actions"><Button type="submit">Сохранить назначение</Button><Button type="button" variant="outline" onclick={closeForm}>Отмена</Button></div>
          </form>
        {/if}
        {#each data.grants.filter(g=>!studentId || g.student_id === studentId || data?.groups.some(group=>group.id===g.group_id && group.members.includes(studentId))) as row (row.id)}
          <div class="item admin-panel">
            <div>
              <strong>{row.student_id ? login(row.student_id) : 'Группа · '+title(data.groups, row.group_id)} → {title(data.courses, row.course_id)}</strong>
              {#if row.folder_id}<div>{data.challenges.find(c => c.id===row.folder_id && c.project_id===row.project_id)?.name || row.folder_id}</div>{/if}
              <p class="admin-subtitle">{grantStatus(row)} · {row.starts || 'Сразу'} — {row.ends || 'Бессрочно'}</p>
            </div>
            {#if admin && (!studentId || row.student_id)}
              <div class="actions">
                {#if !row.revoked}<Button size="sm" variant="outline" onclick={() => grant = {...row}}>Изменить</Button>{/if}
                <Button size="sm" variant="outline" onclick={() => save('grants', {...row, revoked:!row.revoked})}>{row.revoked ? 'Вернуть' : 'Отозвать'}</Button>
              </div>
            {/if}
          </div>
        {:else}<p class="admin-state">Назначений пока нет.</p>{/each}
      {:else if section === 'profiles' && admin}
        <p class="admin-subtitle">Личные настройки имеют приоритет. Если у ученика несколько групп, действуют все ограничения, инструкции объединяются в алфавитном порядке профилей до 4 000 символов.</p>
        {#if profile}
          <form class="admin-panel admin-stack" onsubmit={event=>{event.preventDefault(); if (profile) void save('profiles',{...profile,id:profile.id || null});}}>
            <label class="admin-field">Название профиля<input required maxlength="100" bind:value={profile.name} /></label>
            <PolicyFields bind:policy={profile.policy} />
            <div class="actions"><Button type="submit">Сохранить профиль</Button><Button type="button" variant="outline" onclick={closeForm}>Отмена</Button></div>
          </form>
        {:else}<div><Button onclick={()=>profile={id:'',revision:0,name:'',policy:{...defaults}}}>Добавить профиль</Button></div>{/if}
        {#each data.profiles as item (item.id)}
          <div class="item admin-panel">
            <div><strong>{item.name}</strong><p class="admin-subtitle">{data.groups.filter(g=>g.profile_id===item.id).map(g=>g.name).join(', ') || 'Нет назначений'}</p></div>
            <Button variant="outline" onclick={()=>profile={...item,policy:{...item.policy}}}>Изменить</Button>
          </div>
        {/each}
      {/if}
    </fieldset>
  {/if}
</section>

<style>
  fieldset { margin: 0; padding: 0; min-width: 0; border: none; }
  .grid-fields, .members { display: grid; gap: 14px; grid-template-columns: repeat(auto-fit,minmax(min(100%,210px),1fr)); }
  .members { max-height: 260px; overflow: auto; }
  .item, .actions { display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
  .item { justify-content:space-between; }
  .item select { max-width:100%; }
  .item > *, .admin-field { max-width:100%; min-width:0; overflow-wrap:anywhere; }
</style>
