// Public by design — the anon/publishable keys below are meant to ship in
// the browser bundle. Row Level Security (supabase/migrations/0002_rls.sql)
// is what actually protects customer data, not secrecy of these values.
// Never put a `service_role` key here.
window.APP_CONFIG = {
  SUPABASE_URL: "https://xjbyasshhyswthmhmkub.supabase.co",
  SUPABASE_PUBLISHABLE_KEY: "sb_publishable_Bcc5NZjqInO3jSyXZiRjKg_lr22_Ojd",
  CLERK_PUBLISHABLE_KEY: "pk_test_a25vd2luZy1wYW5nb2xpbi03ODcxLmNsZXJrLmFjY291bnRzLmRldiQ",
};
