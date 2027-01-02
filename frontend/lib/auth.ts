export function clearAuthSession() {
  localStorage.removeItem("ks_token");
  localStorage.removeItem("ks_username");
}

/** The request needs a (new) login. `message` can be shown to the user. */
export class LoginRequiredError extends Error {}

/**
 * Turns a 401 response into an error the user understands.
 *
 * `usedToken` is the token the rejected request was sent with. The stored
 * session is only dropped while it still holds that token, so a login made in
 * another tab in the meantime survives.
 */
export function loginRequired(usedToken: string | null): LoginRequiredError {
  if (!usedToken) return new LoginRequiredError("Bitte melde dich an.");
  if (localStorage.getItem("ks_token") === usedToken) clearAuthSession();
  return new LoginRequiredError("Deine Anmeldung ist abgelaufen. Bitte melde dich erneut an.");
}
