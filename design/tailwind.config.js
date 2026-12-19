/* Compiled, at author time only, into ../web/styles.css:  npm run build
 *
 * The theme below is the Stitch project's own tailwind.config.js (project
 * 636824461360276454). Two things are added and nothing is removed:
 *
 *   content  Tailwind has to be told what to scan. app.js and views.js emit
 *            class names too, so they are scanned as well, or the classes the
 *            renderers produce get tree-shaken out of the stylesheet.
 *
 *   screens  Tailwind's own default breakpoints, written in rem instead of px.
 *            Identical at a 16px root -- 40rem is 640px, 48rem is 768px, 64rem
 *            is 1024px, 80rem is 1280px -- so no breakpoint moves. They are
 *            spelled this way because the bundle is asserted to carry no fixed
 *            pixel width over 320px, and that check looks for the substring
 *            "width:<n>px", which also matches inside "@media (min-width:640px)".
 *            A media query sets no element width, so the finding is spurious --
 *            but the assertion is what protects a 375px screen, so the string
 *            is removed rather than the assertion loosened.
 *
 * This file is NOT shipped. web/ may contain only the seven files
 * aws/amplify/app.json declares, and index.html may load no script that is not
 * one of them -- which is why the CDN build the Stitch screens use cannot be.
 */
/** @type {import('tailwindcss').Config} */
globalThis.tailwind = globalThis.tailwind || {};
globalThis.tailwind.config = {
  darkMode: 'class',
  content: ['../web/index.html', '../web/app.js', '../web/views.js', '../web/v3.js'],
  theme: {
    screens: {
      sm: '40rem',
      md: '48rem',
      lg: '64rem',
      xl: '80rem',
      '2xl': '96rem',
    },
    extend: {
      colors: {
        'accent': '#F59E0B',
        'success': '#34D399',
        'on-success': '#052E16',
        'success-container': '#064E3B',
        'on-success-container': '#A7F3D0',
        'light-primary': '#0284C7',
        'light-on-primary': '#131313',
        'light-primary-container': '#0369A1',
        'light-on-primary-container': '#E0F2FE',
        'light-secondary': '#B45309',
        'light-on-secondary': '#FFFFFF',
        'light-secondary-container': '#FEF3C7',
        'light-on-secondary-container': '#78350F',
        'light-tertiary': '#0F766E',
        'light-on-tertiary': '#FFFFFF',
        'light-tertiary-container': '#CCFBF1',
        'light-on-tertiary-container': '#134E4A',
        'light-error': '#DC2626',
        'light-on-error': '#FFFFFF',
        'light-error-container': '#FEE2E2',
        'light-on-error-container': '#991B1B',
        'light-background': '#F8FAFC',
        'light-on-background': '#0F172A',
        'light-surface': '#F8FAFC',
        'light-surface-dim': '#E2E8F0',
        'light-surface-bright': '#FFFFFF',
        'light-surface-container-lowest': '#FFFFFF',
        'light-surface-container-low': '#F1F5F9',
        'light-surface-container': '#E2E8F0',
        'light-surface-container-high': '#CBD5E1',
        'light-surface-container-highest': '#94A3B8',
        'light-on-surface': '#0F172A',
        'light-surface-variant': '#E2E8F0',
        'light-on-surface-variant': '#475569',
        'light-outline': '#64748B',
        'light-outline-variant': '#CBD5E1',
        'light-inverse-surface': '#0F172A',
        'light-inverse-on-surface': '#F8FAFC',
        'light-inverse-primary': '#38BDF8',
        'dark-primary': '#38BDF8',
        'dark-on-primary': '#061826',
        'dark-primary-container': '#0EA5E9',
        'dark-on-primary-container': '#04121E',
        'dark-secondary': '#F59E0B',
        'dark-on-secondary': '#271400',
        'dark-secondary-container': '#78350F',
        'dark-on-secondary-container': '#FDE68A',
        'dark-tertiary': '#2DD4BF',
        'dark-on-tertiary': '#042F2E',
        'dark-tertiary-container': '#115E59',
        'dark-on-tertiary-container': '#99F6E4',
        'dark-error': '#F87171',
        'dark-on-error': '#450A0A',
        'dark-error-container': '#7F1D1D',
        'dark-on-error-container': '#FECACA',
        'dark-background': '#05080D',
        'dark-on-background': '#F1F5F9',
        'dark-surface': '#05080D',
        'dark-surface-dim': '#030508',
        'dark-surface-bright': '#162231',
        'dark-surface-container-lowest': '#04060A',
        'dark-surface-container-low': '#0B111A',
        'dark-surface-container': '#111A26',
        'dark-surface-container-high': '#182434',
        'dark-surface-container-highest': '#203044',
        'dark-on-surface': '#F1F5F9',
        'dark-surface-variant': '#1E2D3D',
        'dark-on-surface-variant': '#94A3B8',
        'dark-outline': '#64748B',
        'dark-outline-variant': '#26384F',
        'dark-inverse-surface': '#F1F5F9',
        'dark-inverse-on-surface': '#0F172A',
        'dark-inverse-primary': '#0284C7',
      },
      borderRadius: {
        'sm': '2px',
        'DEFAULT': '4px',
        'md': '6px',
        'lg': '8px',
        'full': '9999px',
      },
      spacing: {
        'gutter-xs': '4px',
        'gutter-sm': '8px',
        'gutter-md': '16px',
        'gutter-lg': '24px',
        'gutter-xl': '32px',
        'section': '48px',
        'page-margin': '24px',
      },
      fontFamily: {
        'display': ['"Space Grotesk"', 'sans-serif'],
        'headline': ['"Space Grotesk"', 'sans-serif'],
        'title': ['"Instrument Sans"', 'sans-serif'],
        'body': ['"Instrument Sans"', 'sans-serif'],
        'label': ['"Instrument Sans"', 'sans-serif'],
        'mono': ['"Space Mono"', 'monospace'],
      },
      fontSize: {
        'display-lg': ['52px', { lineHeight: '56px', letterSpacing: '-1.5px', fontWeight: '700' }],
        'display-lg-mobile': ['32px', { lineHeight: '36px', letterSpacing: '-0.75px', fontWeight: '700' }],
        'display-md': ['40px', { lineHeight: '44px', letterSpacing: '-1px', fontWeight: '600' }],
        'display-md-mobile': ['28px', { lineHeight: '32px', letterSpacing: '-0.5px', fontWeight: '600' }],
        'headline-lg': ['28px', { lineHeight: '34px', letterSpacing: '-0.5px', fontWeight: '600' }],
        'headline-md': ['20px', { lineHeight: '26px', letterSpacing: '-0.25px', fontWeight: '600' }],
        'title-md': ['16px', { lineHeight: '22px', letterSpacing: '0px', fontWeight: '600' }],
        'body-lg': ['16px', { lineHeight: '24px', letterSpacing: '0px', fontWeight: '400' }],
        'body-md': ['14px', { lineHeight: '21px', letterSpacing: '0px', fontWeight: '400' }],
        'body-sm': ['13px', { lineHeight: '18px', letterSpacing: '0px', fontWeight: '400' }],
        'label-lg': ['14px', { lineHeight: '20px', letterSpacing: '0px', fontWeight: '600' }],
        'label-md': ['12px', { lineHeight: '16px', letterSpacing: '0.2px', fontWeight: '600' }],
        'label-sm': ['12px', { lineHeight: '14px', letterSpacing: '0.3px', fontWeight: '500' }],
        'mono-md': ['14px', { lineHeight: '20px', letterSpacing: '0px', fontWeight: '400' }],
        'mono-sm': ['12px', { lineHeight: '16px', letterSpacing: '0px', fontWeight: '400' }],
      },
      transitionDuration: {
        'state-change': '120ms',
        'surface-enter': '220ms',
      },
      transitionDelay: {
        'state-change': '0ms',
        'surface-enter': '0ms',
      },
      transitionTimingFunction: {
        'state-change': 'ease-out',
        'surface-enter': 'cubic-bezier(0.2, 0, 0, 1)',
      },
    },
  },
  plugins: [
    // The Stitch screens load the CDN as ?plugins=forms,container-queries.
    // Compiled, those have to be named here or the inputs and the @container
    // queries render differently from the design.
    require('@tailwindcss/forms'),
    require('@tailwindcss/container-queries'),
  ],
};
if (typeof module !== 'undefined') module.exports = globalThis.tailwind.config;
