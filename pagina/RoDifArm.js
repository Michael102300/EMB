import * as THREE from "https://cdn.jsdelivr.net/npm/three@0.158/build/three.module.js";

export class RoDifArm {
  constructor(scene, bus, options = {}) {
    this.bus = bus;
    this.scene = scene;

    const beat = 1;
    const n_beats = 5;
    const tiempo = n_beats * beat;
    const d = 1;
    const R = 2.5;
    const omega = Math.PI / tiempo;
    const vel_lin = omega * R;

    // Secuencia interna por defecto (Mantiene unidades internas: radianes)
    this.sequences = {
      ymca: [
        { v: 1, w: 0, alpha0: 0, time: 4 },
        { v: 0, w: -Math.PI / 4, alpha0: -Math.PI / 2, alpha1: 0, time: 2 },
        { v: vel_lin, w: omega, time: tiempo },
        {
          v: 0,
          w: 0,
          alpha0: Math.PI / 2,
          alpha1: (6 * Math.PI) / 16,
          alpha2: -(6 * Math.PI) / 16,
          time: 2,
        },
        { v: -vel_lin, w: omega, time: tiempo },
        { v: 1, w: 0, alpha0: 0, time: 2 },
        {
          v: 0,
          w: -Math.PI / 4,
          alpha0: Math.PI / 2,
          alpha1: (6 * Math.PI) / 16,
          alpha2: -(6 * Math.PI) / 16,
          time: 2,
        },
        { v: -vel_lin, w: omega, time: tiempo },
        { v: 0, w: 0, alpha0: -Math.PI / 2, alpha1: 0, alpha2: 0, time: 2 },
        { v: vel_lin, w: omega, time: tiempo },
      ],
    };
    this.sequence = [];

    this.state = {
      x: options.x ?? 0,
      y: options.y ?? 0,
      beta: options.beta ?? 0,
      alpha0: options.alpha0 ?? 0,
      alpha1: options.alpha1 ?? (76 * Math.PI) / 180, // Iniciar hombro un poco levantado
      alpha2: options.alpha2 ?? 0,
    };

    this.group = new THREE.Group();
    scene.add(this.group);
    scene.addAnimation(this);

    this._build();

    this.currentStep = null;
    this.timeLeft = 0;
    this.initialAngles = {};

    // Iniciar suscripciones
    this.attachSubscriptions();
  }

  attachSubscriptions() {
    // 1. ESCUCHAR EL NUEVO COMANDO UNIFICADO
    this.bus.sub_pre("robot/cmd", (topic, msg) => {
      if (!msg || typeof msg !== "object") return;

      // Conversión de Grados (HTML) a Radianes (Three.js)
      const rad = Math.PI / 180;

      // Escalar porcentajes de velocidad del joystick a unidades 3D
      const v_scale = 0.05;
      const w_scale = 0.02;

      // Crear un "paso" dinámico usando la información del joystick/sliders
      const manualStep = {
        v: (msg.v !== undefined ? msg.v : 0) * v_scale,
        w: (msg.w !== undefined ? msg.w : 0) * w_scale,
        // Traducimos 'alfa' (del JSON unificado) a 'alpha' (del motor 3D)
        alpha0: msg.alfa0 !== undefined ? msg.alfa0 * rad : this.state.alpha0,
        alpha1: msg.alfa1 !== undefined ? msg.alfa1 * rad : this.state.alpha1,
        alpha2: msg.alfa2 !== undefined ? msg.alfa2 * rad : this.state.alpha2,
        time: msg.duration > 0 ? msg.duration : 0.1, // Prevenir time=0 para evitar NaN
      };

      // Ejecutar inmediatamente como una secuencia de 1 paso
      this.sequences["manual_cmd"] = [manualStep];
      this.runSequence("manual_cmd");
    });

    // 2. ESCUCHAR COREOGRAFÍAS (Mantenemos compatibilidad)
    this.bus.sub_pre("RPi/sequence", (topic, msg) => {
      if (msg.action === "create") {
        this.sequences[msg.sequence.name] = msg.sequence.states;
      }
      if (msg.action === "execute_now") {
        if (!msg.name) return;
        this.runSequence(msg.name);
      }
    });

    console.log("RoDifArm 3D: Escuchando a", this.bus.prefix);
  }

  _build() {
    const base = new THREE.Mesh(
      new THREE.BoxGeometry(2, 0.5, 2),
      new THREE.MeshBasicMaterial({ color: 0x0077ff }),
    );
    base.position.y = 0.3;
    this.group.add(base);
    this.base = base;

    const wheelGeometry = new THREE.CylinderGeometry(0.4, 0.4, 0.5, 32);
    const wheelMaterial = new THREE.MeshBasicMaterial({ color: 0x222222 });

    const wheelOffsets = [
      [0.7, 0.4, 1.2],
      [0.7, 0.4, -1.2],
      [-0.7, 0.4, 1.2],
      [-0.7, 0.4, -1.2],
    ];

    wheelOffsets.forEach(([x, y, z]) => {
      const wheel = new THREE.Mesh(wheelGeometry, wheelMaterial);
      wheel.rotation.x = Math.PI / 2;
      wheel.position.set(x, y, z);
      this.group.add(wheel);
    });

    const color_brazo = 0x00fff0;
    const a1 = 0.5;
    const a2 = 1;
    const a3 = 1;

    let geometry = new THREE.BoxGeometry(0.5, a1, 0.5);
    let material = new THREE.MeshBasicMaterial({ color: color_brazo });
    const armBase = new THREE.Mesh(geometry, material);
    armBase.translateY(a1 / 2);
    armBase.translateX(0.6);
    base.add(armBase);
    this.armBase = armBase;

    let shoulder = new THREE.Object3D();
    shoulder.translateY(a1 / 2);
    armBase.add(shoulder);
    this.shoulder = shoulder;

    geometry = new THREE.BoxGeometry(a2, 0.2, 0.2);
    let lowerArm = new THREE.Mesh(geometry, material);
    lowerArm.translateX(a2 / 2);
    shoulder.add(lowerArm);

    let elbow = new THREE.Object3D();
    elbow.translateX(a2 / 2);
    lowerArm.add(elbow);
    this.elbow = elbow;

    geometry = new THREE.BoxGeometry(a3, 0.1, 0.1);
    let arm = new THREE.Mesh(geometry, material);
    arm.translateX(a3 / 2);
    elbow.add(arm);

    let wrist = new THREE.Object3D();
    wrist.translateX(a3 / 2);
    arm.add(wrist);

    geometry = new THREE.TorusGeometry(0.1, 0.01, 3, 9, 5.6);
    let hand = new THREE.Mesh(geometry, material);
    hand.rotation.y = Math.PI / 2;
    hand.rotation.x = Math.PI / 2;
    wrist.add(hand);

    // Escalar el robot para que se vea más grande en la escena
    this.group.scale.set(4, 4, 4);
  }

  addSequence(name, sequence) {
    this.sequences[name] = sequence.map((step) => ({ ...step }));
    this.runSequence(name);
  }

  runSequence(name) {
    if (!this.sequences[name]) return;
    this.currentStep = null;
    this.timeLeft = 0;
    this.sequence = this.sequences[name].map((step) => ({ ...step }));
  }

  _startNextStep() {
    if (this.sequence.length === 0) {
      this.currentStep = null;
      return;
    }

    this.currentStep = this.sequence.shift();
    this.timeLeft = this.currentStep.time > 0 ? this.currentStep.time : 0.1;

    this.initialAngles = {
      alpha0: this.state.alpha0,
      alpha1: this.state.alpha1,
      alpha2: this.state.alpha2,
    };
  }

  update(deltaTime) {
    if (!this.currentStep) {
      this._startNextStep();
      if (!this.currentStep) {
        this._render();
        return;
      }
    }

    // Proteger contra división por cero que destruye el modelo (NaN)
    let t = 1;
    if (this.currentStep.time > 0) {
      t = 1 - this.timeLeft / this.currentStep.time;
    }

    // Asegurarse de que t no se pase de 1
    t = Math.max(0, Math.min(1, t));

    // Usamos ?? 0 para evitar fallos si un comando viene vacío
    const v = this.currentStep.v ?? 0;
    const w = this.currentStep.w ?? 0;

    this.state.x += v * Math.cos(this.state.beta) * deltaTime;
    this.state.y -= v * Math.sin(this.state.beta) * deltaTime;
    this.state.beta += w * deltaTime;

    // Interpolar ángulos
    ["alpha0", "alpha1", "alpha2"].forEach((key) => {
      if (this.currentStep[key] !== undefined) {
        const start = this.initialAngles[key] ?? 0;
        const end = this.currentStep[key];
        this.state[key] = start + (end - start) * t;
      }
    });

    this.timeLeft -= deltaTime;

    if (this.timeLeft <= 0) {
      this._startNextStep();
    }

    this._render();
  }

  _render() {
    if (isNaN(this.state.x) || isNaN(this.state.y)) return;

    // Actualizar la posición y rotación del modelo 3D
    this.group.position.set(this.state.x, 0, this.state.y);
    this.group.rotation.y = this.state.beta;

    this.armBase.rotation.y = this.state.alpha0;
    this.shoulder.rotation.z = this.state.alpha1;
    this.elbow.rotation.z = this.state.alpha2 - this.state.alpha1;

    // ============================================================
    // NUEVO: CENTRAR LA CÁMARA EN EL GEMELO VIRTUAL
    // ============================================================
    // Si tu objeto 'this.scene' tiene acceso directo a la cámara de Three.js,
    // obligamos a la cámara a mirar fijamente el centro del robot en movimiento.
    if (this.scene && this.scene.camera) {
      this.scene.camera.lookAt(this.group.position);

      // OPCIONAL: Si además de mirar al robot quieres que la cámara lo "persiga" manteniendo
      // una distancia constante (cámara en tercera persona), descomenta las siguientes líneas:
      /*
      this.scene.camera.position.x = this.state.x + 0;  // Ajusta el offset en X
      this.scene.camera.position.y = 5;                // Altura de la cámara
      this.scene.camera.position.z = this.state.y + 8;  // Ajusta la distancia en Z
      this.scene.camera.lookAt(this.group.position);
      */
    }
  }
}
