/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./app/templates/**/*.html",
    "./app/templates/**/*.j2",
    "./app/static/**/*.js",
    "./app/components/**/*.{html,js}"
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