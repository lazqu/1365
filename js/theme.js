const themeToggle = document.getElementById('themeToggle');

function updateThemeButton() {
  const isLight = document.documentElement.dataset.theme === 'light';
  themeToggle.setAttribute('aria-checked', String(isLight));
}

themeToggle.addEventListener('click', () => {
  const theme = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem('volunteer_theme', theme); } catch (error) { }
  updateThemeButton();
});
updateThemeButton();
