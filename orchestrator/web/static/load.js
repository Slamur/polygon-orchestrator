// Fills the elements with data-load="<url>" after the page is shown, a few at a time:
// the state of one problem may take up to a second to compute.
const queue = [...document.querySelectorAll("[data-load]")];

async function loadNext() {
  for (let element = queue.shift(); element; element = queue.shift()) {
    try {
      const response = await fetch(element.dataset.load);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      element.innerHTML = await response.text();
    } catch (error) {
      element.textContent = `failed to load: ${error.message} — see the terminal`;
    }
  }
}

for (let i = 0; i < 3; i++) loadNext();
