/* Test controls call our authenticated API; the board password never reaches the browser. */
const BOT = "garazh_rent_bot";
let dialog;
let busy = false;
let authorized = false;
let lastFocus;

function authorization() {
  const data = window.Telegram?.WebApp?.initData;
  if (data) return `tma ${data}`;
  if (["localhost", "127.0.0.1", "[::1]"].includes(location.hostname)
      && new URLSearchParams(location.search).get("dev") === "admin") return "dev admin";
  return "";
}

async function request(path, method = "GET") {
  const auth = authorization();
  const response = await fetch(`/api/${auth ? "admin" : "public"}/controller/${path}`, {
    method, headers: auth ? { Authorization: auth } : {},
    cache: "no-store", redirect: "error", signal: AbortSignal.timeout(18000),
  });
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(result.error?.message || "Не удалось получить ответ сервера.");
    error.code = result.error?.code;
    throw error;
  }
  return result;
}

function message(text, kind = "") {
  const node = dialog.querySelector("[data-controller-message]");
  node.textContent = text;
  node.dataset.kind = kind;
}

function clearStates() {
  for (const node of dialog.querySelectorAll("[data-controller-value]")) {
    node.textContent = "Не проверено";
    delete node.dataset.state;
  }
  dialog.querySelector("[data-controller-time]").textContent = "Нужен свежий запрос к плате";
}

function updateButtons() {
  for (const node of dialog.querySelectorAll("[data-controller-action]")) node.disabled = busy || !authorized;
  dialog.querySelector("[data-controller-controls]").setAttribute("aria-busy", String(busy));
}

function showStates(result) {
  for (const name of ["door_1", "door_2", "lamp"]) {
    const node = dialog.querySelector(`[data-controller-value="${name}"]`);
    node.textContent = name === "lamp" ? (result[name] ? "Включён" : "Выключен") : (result[name] ? "Открыта" : "Закрыта");
    node.dataset.state = result[name] ? "on" : "off";
  }
  const time = new Date(result.observed_at).toLocaleTimeString("ru-RU", { timeZone: "Europe/Moscow" });
  dialog.querySelector("[data-controller-time]").textContent = `Считано в ${time} МСК. Без автоматического обновления`;
}

async function act(action) {
  if (busy || !authorized) return;
  busy = true;
  clearStates();
  updateButtons();
  message(action === "status" ? "Считываем двери и свет с платы…" : "Отправляем одну команду на плату…");
  try {
    const result = await request(action, action === "status" ? "GET" : "POST");
    if (action === "status") {
      showStates(result);
      message("Получен свежий ответ платы. Герконы показывают положение дверей, а не запирание замка.", "success");
    } else if (action === "lamp_on" || action === "lamp_off") {
      message("Команда принята. Проверяем состояние реле света…");
      try {
        const states = await request("status");
        showStates(states);
        message(states.lamp ? "Реле света включено — состояние подтверждено платой." : "Реле света выключено — состояние подтверждено платой.", "success");
      } catch {
        clearStates();
        message("Команда света принята, но считать текущее состояние не удалось. Нажмите «Проверить двери и свет».", "error");
      }
    } else {
      message(action === "unlock"
        ? "Плата приняла команду. Импульс отключит сама плата примерно через секунду. Физическое открытие не подтверждено."
        : "Плата приняла команду света. Нажмите «Проверить двери и свет», чтобы считать состояние.", "success");
    }
  } catch (error) {
    clearStates();
    if (["unauthorized", "forbidden"].includes(error.code)) authorized = false;
    const fallback = action === "status"
      ? "Не удалось получить свежие данные. Проверьте соединение и повторите проверку."
      : "Ответ не получен. Команда могла выполниться. Автоматического повтора не будет.";
    message(error.code ? error.message : fallback, "error");
  } finally {
    busy = false;
    updateButtons();
  }
}

function createDialog() {
  if (!document.querySelector("link[data-controller-css]")) {
    const css = document.createElement("link");
    css.rel = "stylesheet";
    css.href = "css/controller-test.css?v=20261208";
    css.dataset.controllerCss = "";
    document.head.append(css);
  }
  dialog = document.createElement("dialog");
  dialog.className = "controller-dialog";
  dialog.setAttribute("aria-labelledby", "controller-title");
  dialog.innerHTML = `
    <header class="controller-heading">
      <div><span class="controller-eyebrow">GARAGEHUB · СТЕНД ОБОРУДОВАНИЯ</span>
      <h2 id="controller-title">Тест ручек</h2><p>KinCony KC868-A6 · ESPHome</p></div>
      <button type="button" class="controller-close" aria-label="Закрыть">×</button>
    </header>
    <div class="controller-body">
      <div class="controller-access" data-controller-access></div>
      <p class="controller-address" data-controller-address>Адрес платы указан в настройках сервера</p>
      <div data-controller-controls>
        <div class="controller-states">
          <div><span>Первая дверь</span><strong data-controller-value="door_1">Не проверено</strong></div>
          <div><span>Вторая дверь</span><strong data-controller-value="door_2">Не проверено</strong></div>
          <div><span>Свет</span><strong data-controller-value="lamp">Не проверено</strong></div>
        </div>
        <p class="controller-time" data-controller-time>Нужен свежий запрос к плате</p>
        <button type="button" class="btn secondary controller-check" data-controller-action="status" disabled>Проверить двери и свет</button>
        <div class="controller-light">
          <button type="button" class="btn secondary" data-controller-action="lamp_on" disabled>Включить свет</button>
          <button type="button" class="btn secondary" data-controller-action="lamp_off" disabled>Выключить свет</button>
        </div>
        <div class="controller-unlock">
          <div><h3>Импульс замка</h3><p>Одна команда, примерно одна секунда</p></div>
          <button type="button" class="btn primary" data-controller-action="unlock" disabled>Открыть замок</button>
        </div>
      </div>
      <div class="controller-message" data-controller-message role="status" aria-live="polite">Состояния появятся после проверки</div>
      <details class="controller-notes"><summary>Как работает этот тест</summary>
        <p>Кнопки отправляют запросы через сервер GarageHub. Серверу нужен доступ к локальной сети платы. Пароль остаётся на сервере.</p>
        <p>Открытие второй двери включает свет на три минуты. Повторное открытие запускает отсчёт заново. Действующий таймер может выключить свет после ручного включения.</p>
        <p>Замок автоматически повторно не открываем. Перед тестом проверьте показания обоих герконов магнитами.</p>
        <code>GET /binary_sensor/door_1<br>GET /binary_sensor/door_2<br>GET /switch/lamp<br>POST /switch/lamp/turn_on<br>POST /switch/lamp/turn_off<br>POST /button/unlock/press</code>
      </details>
    </div>`;
  document.body.append(dialog);
  dialog.querySelector(".controller-close").onclick = () => dialog.close();
  dialog.addEventListener("close", () => lastFocus?.focus());
  dialog.addEventListener("click", event => {
    if (event.target === dialog) {
      const r = dialog.getBoundingClientRect();
      if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) dialog.close();
    }
  });
  for (const node of dialog.querySelectorAll("[data-controller-action]")) node.onclick = () => act(node.dataset.controllerAction);
}

export async function openControllerTest() {
  if (!dialog) createDialog();
  if (dialog.open) return;
  lastFocus = document.activeElement;
  dialog.showModal();
  if (busy) return;
  authorized = false;
  clearStates();
  updateButtons();
  const access = dialog.querySelector("[data-controller-access]");
  access.replaceChildren();
  message("Проверяем доступ…");
  try {
    const config = await request("config");
    authorized = true;
    access.textContent = config.access_mode === "public"
      ? "Тестовый доступ открыт посетителям сайта. Кнопки управляют реальным оборудованием."
      : `Доступ администратора подтверждён: ${config.user_name}`;
    dialog.querySelector("[data-controller-address]").textContent = `Плата: ${config.address}`;
    message("Можно отправлять команды. Нажмите «Проверить двери и свет», чтобы проверить связь.");
  } catch (error) {
    if (["unauthorized", "forbidden"].includes(error.code)) {
      const link = document.createElement("a");
      link.className = "btn secondary";
      link.href = `https://t.me/${BOT}?start=controller`;
      link.textContent = "Войти через Telegram";
      access.append(link);
    }
    message(error.message || "Не удалось проверить доступ.", "error");
  }
  updateButtons();
}

export function mountControllerTest() {
  if (document.querySelector("[data-controller-launch]")) return;
  createDialog();
  const button = document.createElement("button");
  button.type = "button";
  button.className = "controller-launch";
  button.dataset.controllerLaunch = "";
  button.textContent = "Тест ручек";
  button.onclick = openControllerTest;
  document.body.append(button);
}
