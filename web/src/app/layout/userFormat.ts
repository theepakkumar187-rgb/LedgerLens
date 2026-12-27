export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const first = parts[0]?.[0] ?? '';
  const last = parts.length > 1 ? (parts[parts.length - 1]?.[0] ?? '') : '';
  return `${first}${last}`.toUpperCase() || '?';
}

export function departmentSummary(me: {
  allDepartments: boolean;
  departments: { name: string }[];
}): string {
  if (me.allDepartments) return 'All departments';
  if (me.departments.length === 0) return 'No department';
  return me.departments.map((d) => d.name).join(', ');
}
