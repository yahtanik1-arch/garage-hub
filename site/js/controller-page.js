import { mountControllerTest, openControllerTest } from "./controller-test.js?v=20261209-public";

window.Telegram?.WebApp?.ready();
window.Telegram?.WebApp?.expand();
mountControllerTest();
openControllerTest();
