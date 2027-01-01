# Spec: Pantalla 2 «Prepara tu set» (Etapa 2 del flujo)

- **Estado:** `ready`
- **Fecha:** 2027-01-01
- **Alcance:** ui + persistence
- **Predecesor:** `harness/specs/startup-flow/`

## Objetivo

La Etapa 2 del flujo guiado (① Soltar pista → ② Preparar set → ③ Elegir tono
inicial → ④ Sesión de DJ set) pasa a ser una **pantalla propia a pantalla
compleza**, adaptada del mockup provisto a los tokens/estilos/fuentes reales
de la app (sin CDN ni fuentes nuevas): título «Prepara tu set.», tres
métricas del set, campo de nombre editable y CTA «Ver combinaciones Camelot»
que abre el diálogo Organizar Set (paso 3). El dashboard actual (biblioteca,
curva de energía, gate) sigue existiendo y se alcanza con un control
secundario.

## Requisitos y criterios de aceptación

- [x] **AC-1:** Con `flowStep === 2` se muestra `#prepare-stage` a pantalla
      completa (título, rejilla de 3 métricas, campo Nombre, CTA) y
      `#prepare-view` queda oculta; el indicador marca el paso 2 como activo
      y el paso 1 como completado.
- [x] **AC-2:** Las métricas se actualizan con el estado:
      **Tracks** = nº de pistas; **Minutos totales** = suma bruta de las
      duraciones; **Aprox. con mezclas** = duración estimada del set
      (la misma que ya descuenta los cruces), resaltada en azul. Con 0 pistas
      muestran `0` / `00:00` / `~0 min`.
- [x] **AC-3:** El campo **Nombre** muestra el nombre real del set, se edita
      en línea y al confirmar (Enter o salir del campo) invoca `rename_set`;
      el nuevo nombre persiste entre sesiones y se refleja en
      `#hero-set-name`, `#summary-set-name` y `#rail-set-item`.
- [x] **AC-4:** El CTA **«Ver combinaciones Camelot»** abre el diálogo
      Organizar Set (paso 3 del flujo) y está deshabilitado cuando no hay
      pistas.
- [x] **AC-5:** Un control secundario **«Ver biblioteca y curva»** muestra
      `#prepare-view` sin cambiar de paso, y desde el dashboard hay un
      retorno al resumen.
- [x] **AC-6:** Cerrar el diálogo Organizar Set regresa al mismo sitio del
      paso 2 (resumen o biblioteca) desde el que se abrió.
- [x] **AC-7:** Retrocompatibilidad: un HTML cacheado sin `#prepare-stage` no
      rompe la app (guard-clauses), y si el backend no expone `rename_set`
      la UI avisa sin crashear.
- [x] **AC-8:** `node --check`, `node --test`, `ruff`, `mypy src` y `pytest`
      pasan (gate único `harness\verify.ps1`).

## Requisitos de backend (nombre del set)

- [x] **B-1:** Nuevo caso de uso `application/rename_set.py` (un archivo = un
      caso de uso), con validación de nombre (no vacío, longitud máxima).
- [x] **B-2:** El nombre se persiste en SQLite (no en el audio ni en el
      plan) y se expone en la respuesta de `get_state` como `set_name`.
- [x] **B-3:** Método `rename_set` expuesto al objeto `api` de pywebview con
      el mismo patrón que `import_audio` / `approve_all`, devolviendo el
      estado actualizado.
- [x] **B-4:** Tests unitarios del caso de uso y del método de UI
      (`tests/unit/test_web_app.py`), incluido el caso de nombre inválido.

## NO-goals (fuera de alcance)

- No cambiar el gate de aprobación, la caché SHA-256 de ondas ni el plan.
- No rediseñar el dashboard de Preparar; solo añadir el retorno al resumen.
- No cambiar el diseño de las Etapas 3 y 4 (rueda Camelot y Cabina).
- No añadir fuentes, CDNs ni tokens de color nuevos.

## Preguntas abiertas

- Ninguna (alcance cerrado con el usuario: pantalla propia en el paso 2 y
  nombre editable con API nueva).
