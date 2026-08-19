// Shared Clerk + Supabase bootstrap for every owner-facing page (index,
// builder, dashboard). The public form (s.html) does not use this — it
// never signs in, it only needs an anon Supabase client.
//
// Supabase reads the signed-in user via Clerk's native third-party auth
// integration: no JWT template, no shared secret. `accessToken` just hands
// Supabase whatever Clerk's current session token is on each request.
async function initApp({ onReady }) {
  // Loaded via the CDN script's data-clerk-publishable-key attribute, which
  // means window.Clerk is already a live instance here, not a constructor —
  // do not `new` it.
  const clerk = window.Clerk;
  await clerk.load();

  const appEl = document.getElementById("app");
  const signInEl = document.getElementById("clerk-sign-in");

  if (!clerk.user) {
    if (appEl) appEl.style.display = "none";
    if (signInEl) {
      signInEl.style.display = "";
      clerk.mountSignIn(signInEl, {
        afterSignInUrl: window.location.href,
        afterSignUpUrl: window.location.href,
      });
    }
    return;
  }

  if (signInEl) signInEl.style.display = "none";
  if (appEl) appEl.style.display = "";

  const userButtonEl = document.getElementById("clerk-user-button");
  if (userButtonEl) clerk.mountUserButton(userButtonEl);

  const supabase = window.supabase.createClient(
    window.APP_CONFIG.SUPABASE_URL,
    window.APP_CONFIG.SUPABASE_PUBLISHABLE_KEY,
    {
      accessToken: async () => {
        try {
          return (await clerk.session?.getToken()) ?? null;
        } catch {
          return null;
        }
      },
    }
  );

  await onReady({ clerk, supabase });
}

function escapeHtml(s) {
  const d = document.createElement("div");
  d.innerText = s;
  return d.innerHTML;
}

function showToast(msg, isError) {
  const t = document.getElementById("toast");
  if (!t) return;
  t.textContent = msg;
  t.style.borderColor = isError ? "#E07A62" : "";
  t.style.color = isError ? "#E07A62" : "";
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 3000);
}
