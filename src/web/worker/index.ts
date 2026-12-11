export default {
  fetch(request) {
    const url = new URL(request.url);
    if (url.pathname === "/api/live/ws") return import("./live-mock").then((m) => m.liveMock(request));

    if (url.pathname.startsWith("/api/")) {
      return Response.json({
        name: "Cloudflare",
      });
    }
		return new Response(null, { status: 404 });
  },
} satisfies ExportedHandler<Env>;
