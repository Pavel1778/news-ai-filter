import Header from "../components/Header";
import { apiUrl } from "../lib/api";

export default function LoginPage() {
  return (
    <main className="screen">
      <Header title="PixelNews" />
      <section className="stack">
        <h1>Login</h1>
        <a className="button" href={apiUrl("/auth/google/login")}>Google</a>
      </section>
    </main>
  );
}
