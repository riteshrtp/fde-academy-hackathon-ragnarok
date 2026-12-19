const ERRORS = {
  password: "Enter a password. Any password is accepted for this demo.",
  missing: "Enter your email or customer/staff ID.",
  unknown: "No account matches that email or ID.",
  ambiguous: "That email is shared by more than one staff account. Sign in with your staff ID, for example ST-011.",
};

const errorBox = document.getElementById("error");
const params = new URLSearchParams(window.location.search);
const code = params.get("error");
if (code && ERRORS[code]) {
  errorBox.textContent = ERRORS[code];
  errorBox.classList.add("show");
}

document.getElementById("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  errorBox.classList.remove("show");
  const email = document.getElementById("email").value.trim();
  const password = document.getElementById("password").value;
  try {
    const res = await fetch("/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({ email, password }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      errorBox.textContent = data.error || "Could not sign in.";
      errorBox.classList.add("show");
      return;
    }
    window.location.href = "/chat";
  } catch (err) {
    errorBox.textContent = "Could not reach the claims desk. Try again.";
    errorBox.classList.add("show");
  }
});
