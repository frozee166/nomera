/* Local Telegram WebApp facade for the preview server only. */
(() => {
  const handlers = new Map();
  const noop = () => {};
  const button = () => ({
    text: '', color: '#e8c07a', textColor: '#121212', isVisible: false, isActive: true,
    isProgressVisible: false, setText(v) { this.text = v; }, show() { this.isVisible = true; },
    hide() { this.isVisible = false; }, enable() { this.isActive = true; }, disable() { this.isActive = false; },
    showProgress() { this.isProgressVisible = true; }, hideProgress() { this.isProgressVisible = false; },
    setParams(v) { Object.assign(this, v); }, onClick(fn) { this._click = fn; }, offClick(fn) { if (this._click === fn) this._click = null; },
  });
  const webApp = {
    initData: 'preview-init-data-not-valid-for-production',
    initDataUnsafe: { user: { id: 1000000001, first_name: 'Demo', last_name: 'Player', username: 'demo_player', language_code: 'ru' }, query_id: 'preview-query' },
    version: '8.0', platform: 'tdesktop', colorScheme: 'dark', themeParams: {
      bg_color: '#121212', secondary_bg_color: '#1b1f1c', text_color: '#f2efe6', hint_color: '#9a968a',
      button_color: '#e8c07a', button_text_color: '#121212', header_bg_color: '#121212',
    }, viewportHeight: 844, viewportStableHeight: 844, isExpanded: true,
    safeAreaInset: { top: 0, bottom: 0, left: 0, right: 0 }, contentSafeAreaInset: { top: 0, bottom: 0, left: 0, right: 0 },
    HapticFeedback: { impactOccurred: noop, notificationOccurred: noop, selectionChanged: noop },
    MainButton: button(), BackButton: { isVisible: false, show() { this.isVisible = true; }, hide() { this.isVisible = false; }, onClick(fn) { this._click = fn; }, offClick(fn) { if (this._click === fn) this._click = null; } },
    SettingsButton: { show: noop, hide: noop, onClick: noop, offClick: noop },
    ready: noop, expand: noop, close: noop, setHeaderColor: noop, setBackgroundColor: noop, setBottomBarColor: noop,
    onEvent(name, fn) { if (!handlers.has(name)) handlers.set(name, new Set()); handlers.get(name).add(fn); },
    offEvent(name, fn) { handlers.get(name)?.delete(fn); },
    sendData: noop, openLink: noop, openTelegramLink: noop, switchInlineQuery: noop,
    showAlert(message, callback) { window.alert(message); callback?.(); },
    showConfirm(message, callback) { callback?.(window.confirm(message)); },
    showPopup(params, callback) { callback?.('close'); },
    enableClosingConfirmation: noop, disableClosingConfirmation: noop,
    isClosingConfirmationEnabled: false, isVerticalSwipesEnabled: true,
    setVerticalSwipesEnabled: noop, requestFullscreen: noop, exitFullscreen: noop,
  };
  window.Telegram = window.Telegram || {};
  window.Telegram.WebApp = webApp;
})();
