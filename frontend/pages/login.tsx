import Header from "../components/Header";

export default function LoginPage() {
  return (
    <main className="screen">
      <Header title="PixelNews" />
      <section className="stack">
        <h1>Вход</h1>
        <a className="button" href="/auth/google/login">Войти через Google</a>
      </section>
    </main>
  );
}
