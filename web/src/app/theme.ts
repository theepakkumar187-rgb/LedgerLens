import {
  ActionIcon,
  Badge,
  Button,
  Card,
  createTheme,
  Drawer,
  Menu,
  Modal,
  Notification,
  Paper,
  Table,
  Tooltip,
  type CSSVariablesResolver,
  type MantineColorsTuple,
} from '@mantine/core';

// Design tokens. Brand blue tuned so that shade 7 on white and white on shade 8 both exceed the
// WCAG 2.1 AA contrast ratio of 4.5:1.
const brand: MantineColorsTuple = [
  '#edf2fc',
  '#dbe3f4',
  '#b4c5e8',
  '#8aa5dc',
  '#6889d2',
  '#5378cc',
  '#476fca',
  '#3a5eb3',
  '#3153a1',
  '#24478f',
];

export const theme = createTheme({
  primaryColor: 'brand',
  primaryShade: { light: 7, dark: 8 },
  colors: { brand },
  white: '#ffffff',
  black: '#14171f',
  defaultRadius: 'md',
  cursorType: 'pointer',
  focusRing: 'auto',
  fontFamily:
    '"Inter Variable", Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif',
  fontFamilyMonospace: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
  fontSizes: { xs: '12px', sm: '13px', md: '14px', lg: '16px', xl: '18px' },
  lineHeights: { xs: '1.4', sm: '1.45', md: '1.5', lg: '1.55', xl: '1.6' },
  spacing: { xs: '8px', sm: '12px', md: '16px', lg: '24px', xl: '32px' },
  radius: { xs: '2px', sm: '4px', md: '6px', lg: '8px', xl: '12px' },
  shadows: {
    xs: '0 1px 2px rgba(16, 24, 40, 0.05)',
    sm: '0 1px 3px rgba(16, 24, 40, 0.08), 0 1px 2px rgba(16, 24, 40, 0.04)',
    md: '0 4px 8px -2px rgba(16, 24, 40, 0.08), 0 2px 4px -2px rgba(16, 24, 40, 0.04)',
    lg: '0 12px 16px -4px rgba(16, 24, 40, 0.08), 0 4px 6px -2px rgba(16, 24, 40, 0.03)',
    xl: '0 20px 24px -4px rgba(16, 24, 40, 0.1)',
  },
  headings: {
    fontWeight: '600',
    sizes: {
      h1: { fontSize: '22px', lineHeight: '1.3' },
      h2: { fontSize: '18px', lineHeight: '1.35' },
      h3: { fontSize: '16px', lineHeight: '1.4' },
      h4: { fontSize: '14px', lineHeight: '1.45' },
    },
  },
  other: {
    headerHeight: 56,
    navbarWidth: 248,
    navbarCollapsedWidth: 64,
  },
  components: {
    Button: Button.extend({ defaultProps: { size: 'sm' } }),
    ActionIcon: ActionIcon.extend({ defaultProps: { variant: 'subtle', color: 'gray' } }),
    Badge: Badge.extend({ defaultProps: { variant: 'light', radius: 'sm' } }),
    Card: Card.extend({ defaultProps: { withBorder: true, radius: 'md', padding: 'lg' } }),
    Paper: Paper.extend({ defaultProps: { radius: 'md' } }),
    // Mantine's notification close button has no accessible name by default.
    Notification: Notification.extend({
      defaultProps: { closeButtonProps: { 'aria-label': 'Close notification' } },
      // The message under a title is gray.6 by default (3.3:1); dimmed passes AA.
      styles: { description: { color: 'var(--mantine-color-dimmed)' } },
    }),
    Menu: Menu.extend({ defaultProps: { shadow: 'md', radius: 'md' } }),
    Modal: Modal.extend({
      defaultProps: { radius: 'md', centered: true, closeButtonProps: { 'aria-label': 'Close' } },
    }),
    // Like notifications, Mantine's drawer close button has no accessible name by default.
    Drawer: Drawer.extend({ defaultProps: { closeButtonProps: { 'aria-label': 'Close' } } }),
    Tooltip: Tooltip.extend({ defaultProps: { withArrow: true, openDelay: 300 } }),
    Table: Table.extend({
      defaultProps: { verticalSpacing: 6, horizontalSpacing: 'sm', fz: 'sm' },
    }),
  },
});

// Mantine's default dimmed text (gray.6 on white, about 3.3:1) fails WCAG 2.1 AA contrast.
// gray.7 on white and dark.1 on dark.7 both exceed 4.5:1. The --ll-* variables are app surfaces.
export const cssVariablesResolver: CSSVariablesResolver = (t) => ({
  variables: {},
  light: {
    '--mantine-color-dimmed': t.colors.gray[7],
    '--ll-app-bg': '#f5f7fa',
    '--ll-surface': '#ffffff',
    '--ll-border': t.colors.gray[3],
    '--ll-nav-active-bg': brand[0],
    '--ll-nav-active-fg': brand[8],
    '--ll-table-header-bg': t.colors.gray[0],
    '--ll-negative': t.colors.red[9],
    // Light variants (badges, alerts) use shade 6 text on a tinted background, about 3:1.
    // Darker shades keep status colours recognisable and pass 4.5:1.
    '--mantine-color-red-light-color': '#a51d1d',
    '--mantine-color-teal-light-color': '#056046',
    '--mantine-color-green-light-color': '#1f6b2f',
    '--mantine-color-yellow-light-color': '#7c5400',
    '--mantine-color-orange-light-color': '#9a3a07',
    '--mantine-color-gray-light-color': t.colors.gray[8],
    '--mantine-color-blue-light-color': '#14467a',
  },
  dark: {
    '--mantine-color-dimmed': t.colors.dark[1],
    // Mantine uses shade 4 for links in dark mode (3.9:1 on dark cards); shade 3 passes AA.
    '--mantine-color-anchor': brand[3],
    '--ll-app-bg': t.colors.dark[8],
    '--ll-surface': t.colors.dark[7],
    '--ll-border': t.colors.dark[4],
    '--ll-nav-active-bg': 'rgba(104, 137, 210, 0.18)',
    '--ll-nav-active-fg': brand[2],
    '--ll-table-header-bg': t.colors.dark[6],
    '--ll-negative': t.colors.red[3],
  },
});
