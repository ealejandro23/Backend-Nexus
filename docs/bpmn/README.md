# Informe de mejora empresarial · BPMN (anexo F)

`mejora-empresarial.drawio` tiene dos páginas en BPMN 2.0 (biblioteca BPMN General de draw.io):

- **AS-IS (Figura 1):** cómo Nexus Retail elige la vitrina y envía campañas sin Nexo, con 3 puntos de dolor numerados en rojo: vitrina igual para todos (conversión 1,5 % frente a la meta de 3,5 %), correos genéricos redactados a mano y decisión semanal con hasta 7 días de desfase.
- **TO-BE (Figura 2):** el mismo proceso con Nexo. Muestra dónde decide el modelo (SageMaker), dónde actúa el LLM (solo redacta, con el cliente seudonimizado), qué pasa cuando fallan (timeout de 200 ms → reserva; LLM caído → texto genérico) y los controles humanos C1, C2 y C3 en verde.

Los nombres de los carriles y tareas coinciden con los contenedores del C4 (`docs/c4/arquitectura.drawio`).
