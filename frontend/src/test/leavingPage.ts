/** Whether the browser would ask before it closes or reloads the page: it does where a listener
 * prevents the event's default. */
export const asksBeforeUnload = (): boolean => {
  const event = new Event('beforeunload', { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
};
