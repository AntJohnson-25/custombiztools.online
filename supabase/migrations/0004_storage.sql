-- =====================================================================
-- 0004_storage.sql — branding assets (logo, cover image)
--
-- Port of backend/branding.py's per-form image slots. Path convention in
-- the bucket is `<form_id>/<kind>.<ext>`, kind in ('logo', 'cover'), so
-- ownership can be checked from the path alone without a lookup table.
--
-- Public bucket: logos/covers are meant to be visible on the public form,
-- same as `forms_public_read` in 0002. Row Level Security on
-- storage.objects still gates every WRITE to the form's own owner.
-- =====================================================================

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'branding', 'branding', true,
  5242880,  -- 5 MB, matches MAX_COVER_BYTES in branding.py (logo's 2MB cap is enforced client-side)
  array['image/png','image/jpeg','image/webp','image/gif','image/svg+xml']
)
on conflict (id) do nothing;

create policy branding_public_read on storage.objects
  for select
  to public
  using (bucket_id = 'branding');

-- name is qualified as storage.objects.name below: public.forms also has a
-- `name` column (the form's title), and inside each EXISTS subquery an
-- unqualified `name` resolves to the nearer table (forms.name), not the
-- outer storage.objects row. That shadowing made every one of these
-- policies unsatisfiable (comparing a form id against its own title)
-- despite looking correct — caught live 2026-08-21.
create policy branding_owner_write on storage.objects
  for insert
  to authenticated
  with check (
    bucket_id = 'branding'
    and exists (
      select 1 from public.forms f
      where f.id::text = split_part(storage.objects.name, '/', 1)
        and f.owner_id = (auth.jwt()->>'sub')
    )
  );

create policy branding_owner_update on storage.objects
  for update
  to authenticated
  using (
    bucket_id = 'branding'
    and exists (
      select 1 from public.forms f
      where f.id::text = split_part(storage.objects.name, '/', 1)
        and f.owner_id = (auth.jwt()->>'sub')
    )
  );

create policy branding_owner_delete on storage.objects
  for delete
  to authenticated
  using (
    bucket_id = 'branding'
    and exists (
      select 1 from public.forms f
      where f.id::text = split_part(storage.objects.name, '/', 1)
        and f.owner_id = (auth.jwt()->>'sub')
    )
  );
