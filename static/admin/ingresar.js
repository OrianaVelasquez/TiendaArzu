// Ingreso al panel. El servidor guarda la sesión en una cookie que JavaScript
// no puede leer: acá solo se envían los datos y se muestra el resultado.
import { api, ocupado } from "./panel.js";

const formulario = document.querySelector("[data-ingreso]");
const usuario = document.getElementById("usuario");
const password = document.getElementById("password");
const error = formulario.querySelector("[data-error]");
const boton = formulario.querySelector('button[type="submit"]');

function mostrarError(texto, campo) {
  error.textContent = texto;
  for (const c of [usuario, password]) c.removeAttribute("aria-invalid");
  if (campo) {
    campo.setAttribute("aria-invalid", "true");
    campo.focus();
  }
}

usuario.focus();

formulario.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  if (!usuario.value.trim()) return mostrarError("Escribí tu usuario.", usuario);
  if (!password.value) return mostrarError("Escribí tu contraseña.", password);
  mostrarError("");

  ocupado(boton, true, "Ingresando…");
  const siguiente = encodeURIComponent(formulario.dataset.siguiente || "/admin");
  try {
    const respuesta = await api(`/admin/api/ingresar?siguiente=${siguiente}`, {
      metodo: "POST",
      datos: { usuario: usuario.value.trim(), password: password.value },
      redirigir: false,
    });
    location.assign(respuesta.siguiente || "/admin");
  } catch (e) {
    ocupado(boton, false);
    password.value = "";
    mostrarError(e.message, e.estado === 429 ? null : password);
  }
});
