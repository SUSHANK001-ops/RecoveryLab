CREATE TABLE public.recoverylab_items (
    id INTEGER PRIMARY KEY,
    payload TEXT NOT NULL
);
INSERT INTO public.recoverylab_items (id, payload)
SELECT id, 'recoverylab-sample-' || id
FROM generate_series(1, 1000) AS id;
