// Pure client-side SPA: the dashboard talks to the FastAPI server with a JWT
// held in localStorage, so there is nothing to render or fetch on the server.
export const ssr = false;
export const prerender = false;
