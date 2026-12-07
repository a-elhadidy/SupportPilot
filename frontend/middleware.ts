export { auth as middleware } from "@/auth";

// Protect the admin dashboard (admin role) and the customer's orders page.
export const config = { matcher: ["/admin/:path*", "/orders/:path*"] };
