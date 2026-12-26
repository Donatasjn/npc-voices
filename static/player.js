import {
  aiLine, autoGrow, avatar, busy, chatFeed, codeField, composer, confirmDanger, emblem, field, h, icon, makeApi, poll, router,
  searching, toast,
} from "./common.js";

const TOKEN = "npc-player-token";
const MASTER_KEY = "npc-master-key";
const HOME = "npc-home";
const app = document.getElementById("app");
const query = new URLSearchParams(location.search);

// Своё окно программы открывает страницу с ключом: /#key=<ключ мастера>.
const owner = location.hash.match(/^#key=([\w-]+)$/);
if (owner) {
  localStorage.setItem(MASTER_KEY, owner[1]);
  history.replaceState(null, "", "/#/");
}
const desktop = location.hostname === "localhost" && Boolean(localStorage.getItem(MASTER_KEY));

// Ссылка для возврата от мастера: /#t=<токен>
const returning = location.hash.match(/^#t=([\w-]+)$/);
if (returning) {
  localStorage.setItem(TOKEN, returning[1]);
  history.replaceState(null, "", "/#/party");
}

// Сюда привела программа на компьютере игрока: запоминаем, куда вернуться. Чужие адреса не принимаем.
if (/^http:\/\/localhost:80\d\d$/.test(query.get("home") ?? "")) sessionStorage.setItem(HOME, query.get("home"));
const home = sessionStorage.getItem(HOME);

// Приглашение /?code=...: у одного игрока может быть несколько партий, вход в каждую хранится отдельно.
let invited = query.get("code")?.toUpperCase() ?? "";
if (invited) {
  const known = localStorage.getItem(`${TOKEN}:${invited}`);
  if (known) localStorage.setItem(TOKEN, known);
  else localStorage.removeItem(TOKEN);
  history.replaceState(null, "", known ? "/#/party" : "/#/join");
}

const signedIn = () => Boolean(localStorage.getItem(TOKEN));
const go = (path) => { location.hash = `#${path}`; };

function forgetEntry() {
  const stale = localStorage.getItem(TOKEN);
  for (const key of Object.keys(localStorage)) if (localStorage.getItem(key) === stale) localStorage.removeItem(key);
}

const api = makeApi(() => localStorage.getItem(TOKEN), (error) => {
  forgetEntry();
  toast(error.message, "error");
  show();
});
const ownApi = makeApi(() => localStorage.getItem(MASTER_KEY));

// --- начальный экран своего окна: кто вы сегодня ---
function homePage(root) {
  const button = h("button", { class: "primary wide" }, "Подключиться");
  const status = h("div", { role: "status" });
  const code = codeField({ onfull: () => connect() });
  async function connect() {
    if (button.disabled) return;
    status.replaceChildren(searching("Ищем партию рядом и в интернете…"));
    await busy(button, async () => {
      const { url } = await ownApi("POST", "/api/m/find", { code: code.value });
      if (url) location.href = `${url}/?code=${code.value}&home=${encodeURIComponent(location.origin)}`;
      else {
        invited = code.value;
        localStorage.removeItem(TOKEN);
        go("/join");
      }
    });
    status.replaceChildren();
  }
  const ai = aiLine(ownApi);
  root.append(h("main", { class: "home" },
    h("div", { class: "hero" }, emblem(), h("h1", {}, "Голоса NPC"), h("p", { class: "lead" }, "Кем вы будете сегодня?")),
    h("div", { class: "roles" },
      h("form", { class: "role", onsubmit: (event) => { event.preventDefault(); connect(); } },
        h("h2", {}, "Играть"),
        h("p", { class: "hint" }, "Введите код партии. Его скажет мастер."),
        code.element, button, status,
        signedIn() && h("a", { class: "button wide", href: "#/party" }, "Вернуться в последнюю партию")),
      h("section", { class: "role" },
        h("h2", {}, "Вести игру"),
        h("p", { class: "hint" }, "Персонажи, игроки, разговоры и приглашения."),
        ai.element,
        h("a", { class: "button wide push", href: "/master" }, "Открыть мастерскую")))));
  code.focus();
  return ai.stop;
}

// --- вход в партию ---
function joinPage(root) {
  const party = h("p", { class: "hint", role: "status" });
  const code = codeField({ value: invited, onchange: () => preview() });
  const name = h("input", { name: "name", required: true, maxLength: 40, autocomplete: "off" });
  const about = autoGrow(h("textarea", { name: "about", rows: 2, maxLength: 1000 }));
  const button = h("button", { class: "primary wide" }, "Войти в партию");
  const taken = h("div", { role: "status" });
  let waiting;

  async function preview() {
    party.textContent = "";
    if (!code.full) return;
    const asked = code.value;
    const found = await api("GET", `/api/join/${asked}`).catch((error) => error);
    if (asked === code.value) party.textContent = found instanceof Error ? found.message : `Партия «${found.name}»`;
  }
  function enter(token) {
    localStorage.setItem(TOKEN, token);
    go("/party");
  }
  function offerReturn() {
    taken.replaceChildren(h("div", { class: "notice" },
      h("span", {}, `Герой «${name.value.trim()}» уже есть в партии. Если это вы, мастер впустит вас обратно. Если нет, выберите другое имя.`),
      h("button", { type: "button", onclick: (event) => busy(event.target, askReturn) }, "Это я, попросить мастера")));
  }
  async function askReturn() {
    const { id } = await api("POST", "/api/return", { code: code.value, name: name.value });
    taken.replaceChildren(searching("Ждём, пока мастер вас впустит…"));
    waiting?.stop();
    waiting = poll(async () => {
      const answer = await api("GET", `/api/return/${id}`);
      if (answer.status === "waiting") return;
      waiting.stop();
      if (answer.status === "allowed") enter(answer.token);
      else taken.replaceChildren(h("div", { class: "notice error" }, "Мастер вас не впустил или просьба устарела. Спросите у него и попробуйте снова."));
    }, 2000);
  }

  root.append(h("main", { class: "page narrow" },
    h("div", { class: "hero small" }, emblem(), h("h1", {}, "Вход в партию"), h("p", { class: "lead" }, "Назовите своего героя, и персонажи мастера заговорят с вами.")),
    h("form", {
      class: "stack panel",
      onsubmit: (event) => {
        event.preventDefault();
        busy(button, async () => {
          waiting?.stop();
          taken.replaceChildren();
          try {
            enter((await api("POST", "/api/join", { code: code.value, name: name.value, about: about.value })).token);
          } catch (error) {
            if (!error.data?.taken) throw error;
            offerReturn();
          }
        });
      },
    },
    field("Код партии", code.input, null, code.element), party,
    field("Имя вашего героя", name),
    field("Что в нём видно со стороны (необязательно)", about, "Например: дворф-жрец в потёртой кольчуге, хромает."),
    taken, button),
    h("p", { class: "footnote" }, desktop || home
      ? h("a", { href: home ?? "#/" }, "На главный экран")
      : h("a", { href: "/master" }, "Я мастер"))));
  preview();
  if (code.full) name.focus();
  else code.focus();
  return () => waiting?.stop();
}

// --- партия ---
function partyPage(root) {
  const title = h("h1");
  const me = h("a", { class: "button", href: "#/me" });
  const pause = h("div", { class: "notice", hidden: true }, "Мастер поставил разговоры на паузу.");
  const list = h("div", { class: "cards arrive" });
  root.append(
    h("header", { class: "bar" },
      (desktop || home) && h("a", { class: "icon-button", href: home ?? "#/", "aria-label": "На главный экран" }, icon("back")),
      title, me),
    h("main", { class: "page" }, pause, list));

  let drawn = "";
  return poll(async () => {
    const state = await api("GET", "/api/p/state");
    localStorage.setItem(`${TOKEN}:${state.session.code}`, localStorage.getItem(TOKEN));
    const snapshot = JSON.stringify(state);
    if (snapshot === drawn) return;
    if (drawn) list.classList.remove("arrive"); // появление показываем один раз, а не при каждом обновлении
    drawn = snapshot;
    title.textContent = state.session.name;
    me.textContent = state.me.name;
    pause.hidden = !state.session.paused;
    list.replaceChildren(...(state.npcs.length
      ? state.npcs.map((npc) => h("a", { class: "card npc-card", href: `#/npc/${npc.id}` },
        avatar(npc, "big"),
        h("div", { class: "card-text" },
          h("h2", {}, npc.name),
          npc.role && h("p", { class: "role-line" }, npc.role),
          h("p", { class: "preview" }, npc.last ? `${npc.last.kind === "player" ? "Вы: " : ""}${npc.last.text.replaceAll("*", "")}` : npc.public_desc))))
      : [h("div", { class: "empty" }, emblem(), h("p", {}, "Рядом пока никого. Персонажи появятся здесь, когда мастер их откроет."))]));
  }, 4000).stop;
}

async function chatPage(root, npcId) {
  const state = await api("GET", "/api/p/state");
  const npc = state.npcs.find((item) => item.id === npcId);
  if (!npc) {
    toast("Этого персонажа сейчас нет рядом.");
    go("/party");
    return undefined;
  }
  const pause = h("div", { class: "notice", hidden: true }, "Мастер поставил разговоры на паузу.");
  const input = composer({
    label: `Реплика для персонажа ${npc.name}`,
    placeholder: "Ваша реплика",
    submit: async (text) => {
      await api("POST", `/api/p/chats/${npcId}`, { text });
      await feed.update();
    },
  });
  const feed = chatFeed({
    npc,
    names: { npc: npc.name, player: state.me.name },
    emptyText: `${npc.name} вас слушает. Действия можно писать в *звёздочках*.`,
    load: (after) => api("GET", `/api/p/chats/${npcId}?after=${after}`),
    retry: () => api("POST", `/api/p/chats/${npcId}/retry`),
    onData: (data) => {
      pause.hidden = !data.paused;
      input.setBlocked(data.paused || data.status === "thinking");
    },
  });
  root.append(h("div", { class: "chat" },
    h("header", { class: "bar" },
      h("a", { class: "icon-button", href: "#/party", "aria-label": "К списку персонажей" }, icon("back")),
      avatar(npc),
      h("div", { class: "bar-title" }, h("h1", {}, npc.name), npc.role && h("p", { class: "role-line" }, npc.role))),
    npc.public_desc && h("details", { class: "about" }, h("summary", {}, "Как выглядит"), h("p", {}, npc.public_desc)),
    feed.element, pause, input.element));
  return feed.stop;
}

async function mePage(root) {
  const { me, session } = await api("GET", "/api/p/state");
  const about = autoGrow(h("textarea", { rows: 4, maxLength: 1000, value: me.about }));
  const button = h("button", { class: "primary" }, "Сохранить описание");
  root.append(
    h("header", { class: "bar" },
      h("a", { class: "icon-button", href: "#/party", "aria-label": "К списку персонажей" }, icon("back")),
      h("h1", {}, me.name)),
    h("main", { class: "page narrow" },
      h("form", {
        class: "stack panel",
        onsubmit: (event) => {
          event.preventDefault();
          busy(button, async () => {
            await api("PATCH", "/api/p/me", { about: about.value });
            toast("Описание сохранено.");
          });
        },
      },
      h("p", { class: "lead" }, `Партия «${session.name}»`),
      field("Что в вашем герое видно со стороны", about, "Персонажи учитывают это в разговоре. Мастер тоже видит описание."),
      h("div", { class: "row between" }, button,
        h("button", {
          class: "danger-text", type: "button",
          onclick: async () => {
            if (!await confirmDanger("Выйти из партии?", "Герой и разговоры останутся у мастера. Чтобы вернуться, введите код партии и то же имя.", "Выйти из партии")) return;
            forgetEntry();
            invited = "";
            if (home) location.href = home;
            else go("/");
          },
        }, "Выйти из партии")))));
}

const guarded = (page) => (root, ...rest) => (signedIn() ? page(root, ...rest) : joinPage(root));
const show = router(app, [
  [/^\/npc\/([\w-]+)$/, guarded(chatPage)],
  [/^\/me$/, guarded(mePage)],
  [/^\/party$/, guarded(partyPage)],
  [/^\/join$/, joinPage],
  [/^\/$/, (root) => (desktop ? homePage(root) : signedIn() ? partyPage(root) : joinPage(root))],
]);
