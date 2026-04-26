export default function Header({ title }: { title: string }) {
  return (
    <header className="header">
      <h1>{title}</h1>
      <nav>
        <a href="/feed">Лента</a>
        <a href="/profile">Профиль</a>
      </nav>
    </header>
  );
}
