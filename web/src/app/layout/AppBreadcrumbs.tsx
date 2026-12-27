import { Anchor, Breadcrumbs, Text } from '@mantine/core';
import { IconChevronRight } from '@tabler/icons-react';
import { Link } from 'react-router-dom';

import { useBreadcrumbs } from './routeHandle';

export function AppBreadcrumbs() {
  const crumbs = useBreadcrumbs();
  if (crumbs.length < 2) return null;
  return (
    <nav aria-label="Breadcrumb">
      <Breadcrumbs
        separator={<IconChevronRight size={12} aria-hidden />}
        separatorMargin={6}
        mb="sm"
      >
        {crumbs.map((crumb, index) =>
          index === crumbs.length - 1 ? (
            <Text key={index} size="xs" c="dimmed" aria-current="page">
              {crumb.label}
            </Text>
          ) : (
            <Anchor key={index} component={Link} to={crumb.path} size="xs" c="dimmed">
              {crumb.label}
            </Anchor>
          ),
        )}
      </Breadcrumbs>
    </nav>
  );
}
