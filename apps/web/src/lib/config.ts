// Public settings: they end up in the browser. Defaults match docker-compose.yml.
export const config = {
  apiUrl: process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:18000",
  keycloakIssuer: process.env.NEXT_PUBLIC_KEYCLOAK_ISSUER ?? "http://localhost:18180/realms/sfai",
  keycloakClientId: process.env.NEXT_PUBLIC_KEYCLOAK_CLIENT_ID ?? "sfai-portal",
  langfuseUrl: process.env.NEXT_PUBLIC_LANGFUSE_URL ?? "http://localhost:13000",
};
