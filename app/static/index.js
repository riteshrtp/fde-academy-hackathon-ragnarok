async function showSession() {
  const note = document.getElementById("session-note");
  const primary = document.getElementById("hero-primary");
  const navLogin = document.getElementById("nav-login");
  try {
    const res = await fetch("/api/me", { credentials: "same-origin" });
    if (!res.ok) return;
    const user = await res.json();
    const role = {
      customer: "Customer",
      claims_executive: "Claims executive",
      claims_manager: "Claims manager",
    }[user.role] || user.role;
    note.textContent = `Signed in as ${user.full_name} · ${role} · ${user.id}`;
    primary.textContent = "Continue to chat";
    primary.href = "/chat";
    navLogin.textContent = "Account";
    navLogin.href = "/chat";
  } catch (err) {
    note.textContent = "You are not signed in yet.";
  }
}

showSession();
