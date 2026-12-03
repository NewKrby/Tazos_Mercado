"use strict";
/* Recorrido guiado con driver.js (https://driverjs.com). Explica cada apartado según la pantalla y el rol.
   - El botón "Ayuda" del encabezado abre el recorrido de la pantalla actual.
   - La primera vez que alguien de cada rol llega a su pantalla de inicio, el recorrido arranca solo. */
(function () {
  const make = window.driver && window.driver.js && window.driver.js.driver;
  const reduced = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  const step = (element, title, description, side = "bottom") => ({ element, popover: { title, description, side, align: "start" } });

  const tours = {
    mercado: () => [
      step("#help", "Ayuda en cualquier pantalla", "Este botón vuelve a abrir el recorrido de la pantalla donde estés."),
      step("#nav", "Menú principal", "Mercado, tu colección (si eres comprador), Seguridad y la Cadena de bloques, donde se ve cómo se registra todo."),
      step("#session", "Tu sesión", state.user ? "Aquí ves tu nombre y tu saldo virtual. Pulsa Salir para cerrar la sesión: tu token se cancela al instante." : "Entra o crea una cuenta de comprador para empezar con $500 de saldo virtual."),
      step("#filters", "Busca y filtra", "Busca por nombre, serie o código, filtra por rareza o por tipo de venta (del mercado o reventa) y ordena por precio."),
      step("#list .tazo", "La ficha de un tazo", "Pasa el mouse y gira sobre su eje. Ves su rareza, si es venta del mercado o reventa, su precio y quién fue su dueño anterior.", "right"),
      step("#list [data-buy], #list [data-login]", "Comprar", "Cada compra se firma con tu llave digital y entra a una cola. Cuando hay suficientes transacciones se agrupan y se mina un bloque nuevo."),
      step("#list [data-hist]", "Trazabilidad", "Abre el historial completo del tazo: cada bloque donde aparece, quién lo firmó y su prueba de Merkle."),
    ],
    coleccion: () => [
      step("main .lead", "Tu saldo", "Cuántos tazos tienes y cuánto saldo virtual te queda."),
      step("#mine .tazo", "Tus tazos", "Cada tazo muestra el precio de salida y quién fue su dueño anterior."),
      step("#mine [data-sell]", "Vender", "Pon un tazo a la venta con tu precio. Al publicarlo firmas una oferta que viaja dentro de la compra, así que la venta queda firmada por ti y por quien compra.", "right"),
      step("main .tablewrap", "Mis compras y ventas", "Tu movimiento con fecha, precio y el bloque donde quedó. Si dice pendiente, tu transacción ya está firmada y espera a entrar a un bloque."),
    ],
    "admin-resumen": () => [
      step("#help", "Ayuda en cualquier pantalla", "Vuelve a abrir este recorrido cuando quieras."),
      step(".tabs", "Secciones del panel", "Resumen, compradores y revendedores, inventario, pruebas de integridad y auditoría."),
      step(".kpis", "Indicadores", "Ventas, volumen, porcentaje de reventa, bloques y transacciones pendientes de entrar a un bloque."),
      step(".two", "Ventas y tazos más movidos", "Ventas por día (mercado contra reventa) y los tazos que más cambian de dueño."),
    ],
    "admin-personas": () => [
      step(".two", "Quién compra y quién revende", "Compras, gasto y ganancia por reventa de cada persona, calculados a partir de la cadena."),
      step(".card:last-of-type", "Reventas con ganancia o pérdida", "Compara lo que pagó cada revendedor contra lo que cobró."),
    ],
    "admin-inventario": () => [
      step("#new-tazo", "Crear tazo", "Acuña un tazo nuevo. La acuñación se firma con la llave del administrador y entra a la cola de transacciones."),
      step("[data-img]", "Imagen", "Cambia la imagen de la ficha. No toca la cadena de bloques.", "left"),
      step("[data-retire]", "Retirar", "Retira un tazo: deja de poder comprarse y queda registrado en la cadena.", "left"),
    ],
    "admin-integridad": () => [
      step("#tamper-card", "Simular una alteración", "Edita una transacción a mano, como si alguien tocara el JSON. Se rompe la raíz de Merkle y el hash del bloque: las compras se cancelan, pero la app sigue funcionando."),
      step("#pending-card", "Transacciones pendientes", "La cola de transacciones firmadas. Con el mínimo se mina un bloque solo; también puedes minarlas ya con el botón."),
      step(".blocks .block", "Un bloque", "Varias transacciones, su raíz de Merkle, el hash, el hash previo y el nonce."),
      step(".blocks [data-proof]", "Prueba de Merkle", "Demuestra que una transacción está en el bloque con solo unos pocos hashes y comprueba sus firmas digitales."),
    ],
    "admin-auditoria": () => [
      step("#audit-status", "Registro encadenado", "Cada entrada guarda el hash de la anterior; si alguien borra o edita una, aquí se avisa."),
      step("#audit-table", "Quién hizo qué", "Accesos, intentos fallidos, bloqueos, 2FA, compras, cambios del administrador y operaciones canceladas, con fecha e IP."),
    ],
    cadena: () => [
      step("#chain-status", "Estado de la cadena", "Se recalculan los hashes, las raíces de Merkle y las firmas, y se compara el inventario con lo que dice la cadena."),
      step("#pending-card", "Cola de transacciones", "Las operaciones firmadas esperan aquí y se agrupan en un bloque."),
      step(".lab", "Laboratorio de minado", "Elige la dificultad y mina para ver cuánto tarda y cuántos intentos necesita. Es solo práctica: no se guarda."),
      step("#blocks .block", "Un bloque", "Agrupa varias transacciones y guarda el hash del anterior."),
      step("#blocks [data-proof]", "Prueba de Merkle", "Comprueba que una transacción está en el bloque y que sus firmas son válidas."),
      step("#blocks .jsonview summary", "Ver el JSON", "Así se guarda realmente el bloque.", "top"),
    ],
    seguridad: () => [
      step("#sec-2fa", "Verificación en dos pasos", "Escanea el QR con Google Authenticator o Authy y confirma con un código. Guarda tus códigos de respaldo."),
      step("#sec-session", "Sesión con token que expira", "Tu sesión es un token JWT de 30 minutos que se renueva mientras uses la app. Tras 5 intentos fallidos la cuenta se bloquea 5 minutos."),
      step("#sec-keys", "Firma digital", "Tus operaciones se firman con tu llave privada y se verifican con esta llave pública."),
    ],
  };

  function key() {
    const h = location.hash || "#/mercado";
    if (h.startsWith("#/coleccion")) return "coleccion";
    if (h.startsWith("#/admin")) return "admin-" + (h.split("/")[2] || "resumen");
    if (h.startsWith("#/cadena")) return "cadena";
    if (h.startsWith("#/seguridad")) return "seguridad";
    return "mercado";
  }

  let active = null;
  function start() {
    if (!make) { toast("No se pudo cargar el recorrido guiado.", "bad"); return; }
    if (active) { active.destroy(); active = null; }
    const steps = (tours[key()] || tours.mercado)().filter((s) => document.querySelector(s.element));
    if (!steps.length) { toast("No hay nada que explicar en esta pantalla todavía.", ""); return; }
    document.getElementById("modal").hidden = true;
    active = make({
      showProgress: true, allowClose: true, animate: !reduced, smoothScroll: !reduced, overlayOpacity: 0.72, stagePadding: 6, stageRadius: 10,
      nextBtnText: "Siguiente", prevBtnText: "Anterior", doneBtnText: "Listo", progressText: "{{current}} de {{total}}",
      popoverClass: "tazos-tour", steps,
      onDestroyed: () => { active = null; },
    });
    active.drive();
  }

  // Primera visita de cada rol: arranca solo, una vez, en su pantalla de inicio.
  function auto() {
    const role = (state.user && state.user.role) || "visitante";
    const k = key(), home = k === "mercado" || k === "admin-resumen";
    if (!home || !make || active) return;
    if (state.user && state.user.must_setup_2fa) return;
    let seen = false;
    try { seen = !!localStorage.getItem("tour_" + role); } catch (_) {}
    if (seen) return;
    setTimeout(() => {
      if (active || !document.querySelector("#list .tazo, .kpis") || !document.getElementById("modal").hidden) return;
      try { localStorage.setItem("tour_" + role, "1"); } catch (_) {}
      start();
    }, 900);
  }

  window.TOUR = { start, auto };
})();
