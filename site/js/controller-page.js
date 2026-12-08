import { mountControllerTest, openControllerTest } from "./controller-test.js?v=20261208";

window.Telegram?.WebApp?.ready();
window.Telegram?.WebApp?.expand();
mountControllerTest();
openControllerTest();
