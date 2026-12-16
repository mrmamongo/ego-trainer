export const accountStatus = {
  active: 'Активен',
  blocked: 'Заблокирован',
  archived: 'В архиве',
};

export type AccountStatus = keyof typeof accountStatus;
