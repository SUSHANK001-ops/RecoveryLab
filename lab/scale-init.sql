-- Only installed in the dedicated recoverylab-scale Compose project.
CREATE TABLE public.recoverylab_scale_marker (id TEXT PRIMARY KEY);
INSERT INTO public.recoverylab_scale_marker VALUES ('recoverylab-scale-v1');
CREATE TABLE public.recoverylab_items (
    id INTEGER PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE public.recoverylab_events (
    id BIGSERIAL PRIMARY KEY,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
