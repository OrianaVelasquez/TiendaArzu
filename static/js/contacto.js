// Formulario de accesorios a medida (página de Contacto).
// Valida los campos y arma la consulta. El backend NO tiene un endpoint para
// consultas, así que el envío usa el canal configurado en contenido/marca.html:
//   whatsapp → abre WhatsApp con el mensaje escrito (la persona lo envía).
//   correo   → abre su programa de correo con el mensaje escrito.
// Si no hay ningún canal, se avisa con honestidad: nunca se simula un envío.

const form = document.querySelector("[data-form-medida]");

if (form) {
  const $ = (sel) => form.querySelector(sel);
  const estado = $("[data-estado-medida]");
  const contacto = $("#m-contacto");
  const etiquetaContacto = $("[data-etiqueta-contacto]");
  const campoOtro = $("[data-campo-otro]");
  const otro = $("#m-otro");
  const canalWhatsapp = (form.dataset.whatsapp || "").replace(/\D/g, "");
  const canalCorreo = (form.dataset.correo || "").trim();

  const medio = () => form.elements.medio.value;
  const tipo = () => form.elements.tipo.value;

  // El campo de contacto cambia según el medio elegido
  function pintarMedio() {
    const porCorreo = medio() === "correo";
    etiquetaContacto.textContent = porCorreo ? "Tu correo electrónico" : "Tu número de WhatsApp";
    contacto.type = porCorreo ? "email" : "tel";
    contacto.inputMode = porCorreo ? "email" : "tel";
    contacto.autocomplete = porCorreo ? "email" : "tel";
    contacto.placeholder = porCorreo ? "nombre@correo.com" : "11 2345 6789";
    limpiar(contacto);
  }
  form.querySelectorAll('input[name="medio"]').forEach((r) => r.addEventListener("change", pintarMedio));

  form.querySelectorAll('input[name="tipo"]').forEach((r) => r.addEventListener("change", () => {
    campoOtro.hidden = tipo() !== "Otro";
    otro.required = tipo() === "Otro";
    mostrarError("m-tipo-error", null, "");
  }));

  /* ---------- Validación ---------- */
  function mostrarError(idError, campo, texto) {
    document.getElementById(idError).textContent = texto;
    if (!campo) return;
    if (texto) campo.setAttribute("aria-invalid", "true");
    else campo.removeAttribute("aria-invalid");
  }
  function limpiar(campo) {
    const id = campo.getAttribute("aria-describedby");
    if (id) mostrarError(id, campo, "");
  }
  form.querySelectorAll("input, textarea").forEach((c) => c.addEventListener("input", () => {
    if (c.getAttribute("aria-invalid")) limpiar(c);
  }));

  function validar() {
    const errores = [];
    const marcar = (campo, idError, texto) => {
      mostrarError(idError, campo, texto);
      if (texto) errores.push(campo || form.querySelector('input[name="tipo"]'));
    };

    const nombre = form.elements.nombre.value.trim();
    marcar(form.elements.nombre, "m-nombre-error", nombre.length >= 2 ? "" : "Escribí tu nombre.");

    const valor = contacto.value.trim();
    if (medio() === "correo") {
      const ok = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(valor);
      marcar(contacto, "m-contacto-error", ok ? "" : "Escribí un correo válido, por ejemplo nombre@correo.com.");
    } else {
      const digitos = valor.replace(/\D/g, "");
      const ok = digitos.length >= 8 && digitos.length <= 15;
      marcar(contacto, "m-contacto-error", ok ? "" : "Escribí un número con código de área, por ejemplo 11 2345 6789.");
    }

    marcar(null, "m-tipo-error", tipo() ? "" : "Elegí qué accesorio querés.");
    if (tipo() === "Otro") {
      marcar(otro, "m-otro-error", otro.value.trim().length >= 2 ? "" : "Contanos qué tipo de accesorio.");
    }

    const idea = form.elements.idea.value.trim();
    marcar(form.elements.idea, "m-idea-error", idea.length >= 10 ? "" : "Contanos un poco más sobre tu idea (al menos 10 caracteres).");

    return errores;
  }

  /* ---------- Mensaje ---------- */
  function armarMensaje() {
    const v = (n) => form.elements[n].value.trim();
    const accesorio = tipo() === "Otro" ? v("otro") : tipo();
    const lineas = [
      "Hola, Arzú. Quiero consultar por un accesorio a medida.",
      "",
      `Nombre: ${v("nombre")}`,
      `Contacto (${medio() === "correo" ? "correo" : "WhatsApp"}): ${v("contacto")}`,
      `Accesorio: ${accesorio}`,
      `Idea: ${v("idea")}`,
    ];
    if (v("colores")) lineas.push(`Colores: ${v("colores")}`);
    if (v("extra")) lineas.push(`Además: ${v("extra")}`);
    return lineas.join("\n");
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    estado.textContent = "";
    estado.dataset.tipo = "";
    const errores = validar();
    if (errores.length) {
      errores[0].focus();
      return;
    }

    const mensaje = armarMensaje();
    if (canalWhatsapp) {
      window.open(`https://wa.me/${canalWhatsapp}?text=${encodeURIComponent(mensaje)}`, "_blank", "noopener");
      estado.dataset.tipo = "ok";
      estado.textContent = "Abrimos WhatsApp con tu consulta escrita. Enviá el mensaje desde ahí para que nos llegue.";
      return;
    }
    if (canalCorreo) {
      const asunto = `Accesorio a medida: ${tipo() === "Otro" ? form.elements.otro.value.trim() : tipo()}`;
      window.location.href = `mailto:${canalCorreo}?subject=${encodeURIComponent(asunto)}&body=${encodeURIComponent(mensaje)}`;
      estado.dataset.tipo = "ok";
      estado.textContent = "Abrimos tu correo con la consulta escrita. Enviá el mensaje desde ahí para que nos llegue.";
      return;
    }
    // Sin canal configurado: no se simula el envío
    estado.dataset.tipo = "aviso";
    estado.textContent = "Todavía no podemos recibir consultas desde este formulario. Muy pronto vas a poder enviarla desde acá.";
  });
}
