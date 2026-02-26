/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./app/templates/**/*.html",
    "./app/templates/**/*.j2",
    "./app/static/**/*.js",
    "./app/components/**/*.{html,js}"
  ],
  safelist: [
    /* Result header desktop spacing – always include so they work from templates */
    'md:gap-6',
    'md:gap-8',
    'md:gap-10',
    'md:gap-x-6',
    'md:gap-x-8',
    'md:gap-x-10',
    'md:pr-6',
    'md:pr-8',
    'md:pr-10',
  ],
  theme: {
    extend: {
      colors: {
        primary: '#eee651',
        'primary-hover': '#e8da2d',
        'primary-focus': '#f9f7c9',
      }
    },
  },
  plugins: [],
} 