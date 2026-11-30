-- Run once in Supabase: Dashboard -> SQL Editor -> New query -> paste -> Run
create table if not exists public.leads (
  place_id        text primary key,
  name            text,
  phone           text,
  whatsapp_link   text,
  area            text,
  address         text,
  category        text,
  website_status  text,
  website_issues  text,
  existing_link   text,
  found_site      text,
  maps_link       text,
  rating          real,
  reviews         integer,
  lead_score      integer,
  search_query    text,
  status          text not null default 'New',
  notes           text default '',
  follow_up       date,
  created_at      timestamptz default now(),
  updated_at      timestamptz default now()
);

create index if not exists leads_status_idx on public.leads (status);
create index if not exists leads_follow_up_idx on public.leads (follow_up);

-- Lock the table: only the server-side service_role key (kept in Streamlit secrets) can use it.
alter table public.leads enable row level security;
