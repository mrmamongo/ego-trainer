<script lang="ts">
  import AIStudent from './AIStudent.svelte';
  import StudentAgent from './StudentAgent.svelte';
  import UserAccount from './UserAccount.svelte';
  import Reviews from './Reviews.svelte';
  import Audit from './Audit.svelte';
  import Learning from './Learning.svelte';
  import Button from '../lib/components/ui/button/Button.svelte';
  import Icon from '../lib/Icon.svelte';

  let { studentId, studentRole, userRole, onBack, onChanged }: {
    studentId: string; studentRole: string; userRole: string; username: string;
    onBack: () => void; onChanged: (role: string, username: string) => void;
  } = $props();

  const admin = $derived(userRole === 'admin');
  let active = $state('profile');
  const sections = $derived([
    ...(admin ? [['profile','Профиль и вход']] : []),
    ...(studentRole === 'student' ? [['learning','Обучение'],['reviews','Проверки']] : []),
    ...(admin && studentRole === 'student' ? [['tutor','Тьютор и бюджет'],['pi','Агент Pi']] : []),
    ...(admin ? [['audit','История']] : []),
  ]);
  const tab = $derived(sections.some(([id]) => id === active) ? active : sections[0]?.[0]);
</script>

<section class="admin-stack">
  <div><Button variant="ghost" class="-ml-3" onclick={onBack}><Icon name="back" size={16} />Все пользователи</Button></div>
  <div class="admin-actions">
    {#each sections as [id, label]}
      <Button variant={id === tab ? 'default' : 'outline'} aria-pressed={id === tab} onclick={() => active = id}>{label}</Button>
    {/each}
  </div>
  {#if tab === 'profile'}<UserAccount {studentId} {onChanged} />
  {:else if tab === 'learning'}<Learning {studentId} {admin} />
  {:else if tab === 'reviews'}<Reviews {studentId} />
  {:else if tab === 'tutor'}<AIStudent {studentId} />
  {:else if tab === 'pi'}<StudentAgent {studentId} />
  {:else if tab === 'audit'}<Audit entityId={studentId} />{/if}
</section>
