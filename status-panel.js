const STATUS_LABELS = {
  calm: "Угроз нет",

  "rocket-danger": "Ракетная опасность",
  "drone-danger": "Беспилотная опасность",
  "aviation-danger": "Авиационная опасность",
  "sea-danger": "Морская опасность",
  "underwater-danger": "Подводная опасность",
  "mvsh-danger": "Опасность МВШ",
  "mrsh-danger": "Опасность МРШ",

  "rocket-attack": "Ракетная атака",
  "drone-attack": "Атака БПЛА",
  "aviation-attack": "Авиационная атака",
  "sea-attack": "Морская атака",
  "underwater-attack": "Подводная атака",
  "mvsh-attack": "Атака МВШ",
  "mrsh-attack": "Атака МРШ",
};

const cards = new Map(
  [...document.querySelectorAll(".city-card")].map((card) => [
    card.dataset.city,
    card,
  ]),
);
const moscowClock = document.querySelector("#moscow-clock");
const statusTicker = document.querySelector("#status-ticker");
const statusTickerTrack = statusTicker.querySelector(".status-ticker-track");
const statusTickerText = document.querySelector("#status-ticker-text");
const moscowTimeFormatter = new Intl.DateTimeFormat("ru-RU", {
  timeZone: "Europe/Moscow",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});
let previousStatuses = new Map();
let wasUnavailable = false;

function updateMoscowClock() {
  const now = new Date();
  moscowClock.dateTime = now.toISOString();
  moscowClock.textContent = moscowTimeFormatter.format(now);
  window.setTimeout(updateMoscowClock, 1000 - now.getMilliseconds());
}

function renderCities(cities) {
  for (const city of cities) {
    const card = cards.get(city.name);
    if (!card || !STATUS_LABELS[city.status]) {
      continue;
    }

    const previousStatus = previousStatuses.get(city.name);
    card.dataset.status = city.status;
    card.querySelector(".status-label").textContent =
      STATUS_LABELS[city.status];

    if (previousStatus && previousStatus !== city.status) {
      card.classList.remove("is-updated");
      void card.offsetWidth;
      card.classList.add("is-updated");
    }
    previousStatuses.set(city.name, city.status);
  }
}

function renderTicker(text) {
  const message = typeof text === "string" ? text.trim() : "";
  statusTicker.hidden = message.length === 0;
  statusTickerText.textContent = message;

  if (!message) {
    return;
  }

  statusTickerTrack.firstElementChild.textContent = message;
  const tickerWidth = statusTicker.clientWidth;
  const textWidth = statusTickerTrack.getBoundingClientRect().width;
  statusTickerTrack.style.setProperty("--ticker-start", `${tickerWidth}px`);
  statusTickerTrack.style.setProperty(
    "--ticker-duration",
    `${Math.max((tickerWidth + textWidth) / 70, 4)}s`,
  );
}

async function refreshCities() {
  try {
    const response = await fetch(`./city_statuses.json?v=${Date.now()}`, {
      cache: "no-store",
    });
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }

    const settings = await response.json();
    renderTicker(settings.ticker);

    const cities = Object.entries(settings)
      .filter(([name]) => cards.has(name))
      .map(([name, statuses]) => {
        const active = Object.entries(statuses)
          .filter(([, isActive]) => isActive)
          .map(([key]) => key);
        // при нескольких активных флагах панель показывает атаку, а не опасность
        const status =
          active.find((key) => key.endsWith("-attack")) || active[0];
        return { name, status };
      });

    renderCities(cities);
    wasUnavailable = false;
  } catch (error) {
    if (!wasUnavailable) {
      console.error("Не удалось получить состояния городов.", error);
    }
    wasUnavailable = true;
  }
}

updateMoscowClock();
refreshCities();
