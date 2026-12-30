# Ferramenta de Automação de Simulações Dam Break no HEC-RAS
# Copyright (C) 2026 Kayky Gabriel dos Santos Silva, Manuella Anaís Rodrigues Fagundes
# Licença GPLv3 — mantenha os créditos ao redistribuir/modificar.

"""Backend revisado para a interface COM do HEC-RAS.

Principais diferenças em relação ao backend original:
- usa late binding (win32com.client.dynamic.Dispatch), sem CastTo/MakePy;
- mantém o estado por instância, em vez de variáveis globais/matriz NumPy fixa;
- não tenta abrir novamente o projeto em um laço infinito;
- não depende de um caminho .rasmap fixo;
- prepara snapshots de planos e executa as simulações em sequência;
- centraliza logs em uma fila que a GUI pode consumir.

A execução COM precisa ser validada no Windows com a mesma versão do HEC-RAS usada
no projeto. Este módulo não substitui a validação hidráulica dos planos alterados.
"""

from __future__ import annotations
import xml.etree.ElementTree as ET
import subprocess
import os
import queue
import re
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any, Iterable, Optional

try:  # pywin32 só existe no Windows
    import pythoncom
    from win32com.client import selecttlb
    from win32com.client import dynamic
except ImportError:  # permite validar/testar as rotinas de texto em outros SOs
    pythoncom = None
    selecttlb = None
    dynamic = None


class Backend:
    """Gerencia o projeto, os parâmetros do plano e a fila de simulações."""

    RUN_KEYS = (
        "Computation Interval",
        "Instantaneous Interval",
        "Mapping Interval",
        "Output Interval",
    )

    def __init__(self) -> None:
        self.hec = None
        self.clsid: Optional[str] = None
        self.project_path: Optional[str] = None
        self.project_title: Optional[str] = None
        self.plan_name: Optional[str] = None
        self.plan_file: Optional[str] = None
        self.geometry_file: Optional[str] = None
        self.unsteady_file: Optional[str] = None
        self.plan_text: Optional[str] = None

        self.RV = False
        self.last_result: Any = None
        self.completed_count = 0
        self.failed_count = 0
        self.started_count = 0

        self._running = False
        self._accept_queue = False
        self._worker_thread: Optional[threading.Thread] = None
        self._pending_snapshots: list[str] = []
        self._lock = threading.RLock()
        self._logs: queue.Queue[str] = queue.Queue()
        self._main_com_initialized = False
        self._closing = False

    # ------------------------------------------------------------------
    # Logging / state
    # ------------------------------------------------------------------
    def log(self, message: Any) -> None:
        self._logs.put(str(message))

    def read_queue(self) -> list[str]:
        messages: list[str] = []
        while True:
            try:
                messages.append(self._logs.get_nowait())
            except queue.Empty:
                break
        return messages

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def queued_count(self) -> int:
        with self._lock:
            return len(self._pending_snapshots)

    @property
    def project_loaded(self) -> bool:
        return bool(self.project_path and self.hec is not None)

    @property
    def plan_loaded(self) -> bool:
        return bool(self.plan_file and self.plan_text is not None)

    def get_plan_details(self) -> dict[str, Optional[str]]:
        return {
            "project": self.project_path,
            "title": self.project_title,
            "plan": self.plan_name,
            "plan_file": self.plan_file,
            "geometry": self.geometry_file,
            "unsteady": self.unsteady_file,
        }

    # ------------------------------------------------------------------
    # COM initialization
    # ------------------------------------------------------------------
    @staticmethod
    def _require_com() -> None:
        if pythoncom is None or dynamic is None or selecttlb is None:
            raise RuntimeError(
                "A automação COM do HEC-RAS exige Windows e pywin32. "
                "Instale pywin32 no mesmo interpretador usado pelo PyCharm."
            )

    def localize_lcid(self, nome_coclass: str = "HECRASController") -> Optional[str]:
        """Localiza o CLSID da coclass HEC-RASController nas Type Libraries."""
        self._require_com()
        assert selecttlb is not None and pythoncom is not None

        matching_typelibs = []
        for typelib_entry in selecttlb.EnumTlbs():
            description = getattr(typelib_entry, "desc", "") or ""
            if re.search(r"HEC\s*River", description, re.IGNORECASE):
                matching_typelibs.append(typelib_entry)

        for typelib_entry in matching_typelibs:
            try:
                major = int(typelib_entry.major)
                minor = int(typelib_entry.minor)
                lcid = int(typelib_entry.lcid)
                typelib = pythoncom.LoadRegTypeLib(
                    typelib_entry.clsid, major, minor, lcid
                )
            except (pythoncom.com_error, ValueError, TypeError, AttributeError):
                continue

            for index in range(typelib.GetTypeInfoCount()):
                try:
                    if typelib.GetTypeInfoType(index) != pythoncom.TKIND_COCLASS:
                        continue
                    type_name, *_ = typelib.GetDocumentation(index)
                    if type_name.casefold() == nome_coclass.casefold():
                        type_info = typelib.GetTypeInfo(index)
                        type_attributes = type_info.GetTypeAttr()
                        clsid = str(type_attributes.iid)
                        self.log(
                            f"Type Library encontrada: {typelib_entry.desc}; "
                            f"Controller CLSID: {clsid}"
                        )
                        return clsid
                except Exception as exc:
                    self.log(f"Aviso ao inspecionar Type Library: {exc}")
        return None

    def _dynamic_dispatch(self, clsid: Optional[str] = None):
        """Cria um objeto COM com late binding, evitando wrappers gen_py."""
        self._require_com()
        assert dynamic is not None
        target = clsid or self.clsid
        if not target:
            raise RuntimeError("CLSID do HEC-RAS não foi localizado.")
        # dynamic.Dispatch sempre usa CDispatch; não chama CastTo/EnsureDispatch.
        return dynamic.Dispatch(target)

    def inicializer(self, caminhofl: str):
        """Inicializa a conexão COM e abre um projeto .prj."""
        try:
            self._require_com()
            project = Path(caminhofl).expanduser().resolve()
            if not project.is_file():
                raise FileNotFoundError(f"Projeto não encontrado: {project}")
            if project.suffix.lower() != ".prj":
                self.log("Aviso: o arquivo selecionado não possui extensão .prj.")

            # O objeto COM principal é criado e utilizado pela thread da GUI.
            assert pythoncom is not None
            if self.running:
                raise RuntimeError("Não é possível trocar de projeto durante uma simulação.")
            if self.hec is not None:
                try:
                    self.hec.QuitRas()
                except Exception:
                    pass
                self.hec = None
            self.plan_name = None
            self.plan_file = None
            self.geometry_file = None
            self.unsteady_file = None
            self.plan_text = None
            self.project_title = None
            with self._lock:
                self._pending_snapshots.clear()

            if not self._main_com_initialized:
                pythoncom.CoInitialize()
                self._main_com_initialized = True

            self.log("Localizando a interface HEC-RASController...")
            self.clsid = self.localize_lcid("HECRASController")
            if not self.clsid:
                raise RuntimeError(
                    "Não encontrei a coclass HEC-RASController na Type Library registrada. "
                    "Confira a instalação/registro do HEC-RAS e sua versão."
                )

            self.log("Inicializando o HEC-RAS por COM (late binding)...")
            self.hec = self._dynamic_dispatch(self.clsid)
            version = self.hec.HECRASVersion()
            self.log(f"HEC-RAS inicializado. Versão: {version}")

            self.project_path = str(project)
            self.hec.Project_Open(self.project_path)
            self.project_title = str(self.hec.CurrentProjectTitle() or "").strip()
            if not self.project_title:
                raise RuntimeError(
                    "O HEC-RAS não confirmou a abertura do projeto. "
                    "Verifique o caminho, permissões e se o projeto já está em uso."
                )

            plans = self._read_plan_names()
            self.log(f"Projeto aberto: {self.project_title}")
            self.log(f"Planos encontrados: {len(plans)}")
            return [
                "HEC-RAS inicializado com sucesso",
                f"Versão: {version}",
                plans,
            ]
        except Exception as exc:
            message = f"Erro ao inicializar o HEC-RAS: {exc}"
            self.log(message)
            return [message]

    def _read_plan_names(self) -> list[str]:
        if self.hec is None:
            raise RuntimeError("HEC-RAS ainda não foi inicializado.")
        raw = self.hec.Plan_Names(None, None, None)
        if isinstance(raw, (tuple, list)):
            names = raw[1] if len(raw) > 1 else []
        else:
            names = raw
        if names is None:
            return []
        if isinstance(names, str):
            # Há versões que devolvem a lista em uma única string.
            names = [line.strip() for line in names.splitlines() if line.strip()]
        return [str(name).strip() for name in names if str(name).strip()]

    def open_project(self, hec, camnh: str):
        """Mantido como método de compatibilidade com o backend anterior."""
        if hec is not None and hec is not self.hec:
            self.hec = hec
        self.project_path = str(Path(camnh).expanduser().resolve())
        self.hec.Project_Open(self.project_path)
        self.project_title = str(self.hec.CurrentProjectTitle() or "").strip()
        if not self.project_title:
            raise RuntimeError("O HEC-RAS não confirmou a abertura do projeto.")
        return self._read_plan_names()

    # ------------------------------------------------------------------
    # Plan selection and safe plan-file editing
    # ------------------------------------------------------------------
    def select_plan(self, opt_plano: str):
        if self.running:
            raise RuntimeError("Não altere o plano selecionado durante uma simulação.")

        self.hec.Plan_SetCurrent(str(opt_plano))
        self.plan_name = str(opt_plano)
        self.plan_file = str(self.hec.CurrentPlanFile())
        self.geometry_file = str(self.hec.CurrentGeomFile())
        self.unsteady_file = str(self.hec.CurrentUnSteadyFile())

        plan_path = Path(self.plan_file)
        if not plan_path.is_file():
            raise FileNotFoundError(f"Arquivo do plano não encontrado: {plan_path}")
        self.plan_text = plan_path.read_text(encoding="utf-8", errors="replace")
        self.log(f"Plano selecionado: {self.plan_name}")
        self.log(f"Arquivo do plano: {self.plan_file}")
        return (
            self.plan_file,
            self.geometry_file,
            self.unsteady_file,
            self.plan_text.split(),
        )

    @staticmethod
    def _has_value(value: Any) -> bool:
        return value is not None and str(value).strip() != ""

    @classmethod
    def _replace_key(cls, text: str, key: str, value: Any) -> str:
        if not cls._has_value(value):
            return text
        pattern = re.compile(
            rf"(?<!\S)({re.escape(key)}[ \t]*=[ \t]*)([^,\s]+)"
        )
        updated, count = pattern.subn(
            lambda match: match.group(1) + str(value).strip().upper(),
            text,
            count = 1
        )
        if count == 0:
            raise ValueError(f"O parâmetro '{key}=' não foi encontrado no arquivo do plano.")
        return updated

    @classmethod
    def _replace_date_fields(cls, text: str, values: Iterable[Any]) -> str:
        date_start, date_end, time_start, time_end = list(values)

        if not any(cls._has_value(v) for v in (date_start, date_end, time_start, time_end)):
            return text

        pattern = re.compile(
            r"Date=(\d+\w+\d+),([^,]+),(\d+\w+\d+),([^,\s]+)"
        )

        match = pattern.search(text)
        print("Quantidade de grupos:", pattern.groups)
        print("Grupos encontrados:", match.groups())

        if not match:
            raise ValueError("Não foi encontrada uma sequência Date= no arquivo do plano.")

        fields = [
            match.group(1),
            match.group(2),
            match.group(3),
            match.group(4)
        ]

        replacements = [date_start, time_start, date_end, time_end]

        for index, value in enumerate(replacements):
            if cls._has_value(value):
                fields[index] = str(value).strip().upper()

        replacement = "Date=" + ",".join(fields)

        return text[:match.start()] + replacement + text[match.end():]

    @classmethod
    def _apply_unsteady_fields(cls, text: str, values: Iterable[Any]) -> str:
        values = list(values)
        if len(values) != 8:
            raise ValueError(
                "Unsteady Flow requer 8 campos: computation, instantaneous, mapping, "
                "output, data inicial, data final, hora inicial e hora final."
            )
        updated = text
        for key, value in zip(cls.RUN_KEYS, values[:4]):
            updated = cls._replace_key(updated, key, value)
        return cls._replace_date_fields(updated, values[4:8])

    @classmethod
    def _apply_breach_fields(cls, text: str, values: Iterable[Any]) -> str:
        values = list(values)
        if len(values) != 8:
            raise ValueError("Breach requer 8 campos.")
        if not any(cls._has_value(value) for value in values):
            return text

        geom_match = re.search(r"(?m)^([ \t]*(?:Breach[ \t]+)?Geom[ \t]*=)([^\r\n]*)(\r?)$", text)
        if not geom_match:
            raise ValueError("Não foi encontrada uma linha Geom= no arquivo do plano.")
        geom_values = geom_match.group(2).split(",")
        if len(geom_values) < 10:
            raise ValueError(
                f"A linha Geom= possui {len(geom_values)} campos; eram esperados pelo menos 10."
            )

        # Índices preservados da estrutura usada no arquivo .p## original.
        geom_indices = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 8, 6: 9}
        for input_index, target_index in geom_indices.items():
            if cls._has_value(values[input_index]):
                geom_values[target_index] = str(values[input_index]).strip()
        geom_replacement = geom_match.group(1) + ",".join(geom_values) + geom_match.group(3)
        updated = text[: geom_match.start()] + geom_replacement + text[geom_match.end() :]

        start_match = re.search(r"(?m)^([ \t]*(?:Breach[ \t]+)?Start[ \t]*=)([^\r\n]*)(\r?)$", updated)
        starting_ws = values[7]
        if cls._has_value(starting_ws):
            if not start_match:
                raise ValueError("Foi informado Starting WS, mas não existe uma linha Start=.")
            start_values = start_match.group(2).split(",")
            if len(start_values) < 6:
                raise ValueError("A linha Start= não possui campos suficientes para Starting WS.")
            # A estrutura legada utiliza o valor nos campos 2 e antepenúltimo.
            start_values[1] = str(starting_ws).strip()
            start_values[-3] = str(starting_ws).strip()
            start_replacement = start_match.group(1) + ",".join(start_values) + start_match.group(3)
            updated = (
                updated[: start_match.start()]
                + start_replacement
                + updated[start_match.end() :]
            )
        return updated

    @staticmethod
    def _write_plan(path: str, content: str) -> None:
        """Grava o plano com substituição atômica na mesma pasta."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
        )
        try:
            backup = target.with_suffix(target.suffix + ".bak")
            if target.exists() and not backup.exists():
                shutil.copy2(target, backup)
            with os.fdopen(fd, "w", encoding="utf-8", errors="replace", newline=None) as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_name, target)
        except Exception:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
            raise

    def apply_plan_changes(
        self,
        unsteady_values: Iterable[Any],
        breach_values: Iterable[Any],
    ) -> tuple[str, str]:
        """Aplica os dois grupos de parâmetros em um único snapshot do plano.

        Enquanto uma simulação está em execução, o snapshot é enfileirado e não
        altera o arquivo físico que o HEC-RAS está utilizando naquele momento.
        """
        with self._lock:
            if not self.plan_loaded or not self.plan_file:
                raise RuntimeError("Selecione um plano antes de salvar parâmetros.")
            candidate = self.plan_text or ""
            candidate = self._apply_unsteady_fields(candidate, unsteady_values)
            candidate = self._apply_breach_fields(candidate, breach_values)

            if self._running and self._accept_queue:
                candidate = self.change_guid(candidate)
                self._pending_snapshots.append(candidate)
                self.plan_text = candidate
                message = (
                    f"Parâmetros adicionados à fila. Próximas simulações pendentes: "
                    f"{len(self._pending_snapshots)}."
                )
                self.log(message)
                return "ENFILEIRADO", candidate

            self._write_plan(self.plan_file, candidate)
            self.plan_text = candidate
            self.log("Parâmetros salvos no arquivo do plano.")
            return "SALVO", candidate

    # Compatibilidade com chamadas da GUI antiga.
    def change_run_window(self, *values):
        blank_breach = [""] * 8
        if len(values) == 6:
            values = list(values) + ["", ""]
        status, content = self.apply_plan_changes(values, blank_breach)
        return status, content

    def change_breach_plan(self, *values):
        blank_unsteady = [""] * 8
        status, content = self.apply_plan_changes(blank_unsteady, values)
        return status, content

    def change_guid(self, file: str) -> str:
        """Gera identificador distinto para snapshots subsequentes, se presente."""
        if not isinstance(file, str):
            return file
        match = re.search(r"(?m)^([ \t]*Short Identifier[ \t]*=)(.*)$", file)
        if not match:
            return file
        with self._lock:
            sequence = self.started_count + len(self._pending_snapshots) + 1
        base = re.sub(r"_\d+$", "", match.group(2).strip())
        new_value = f"{base}_{sequence}"
        return file[: match.start()] + match.group(1) + new_value + file[match.end() :]

    # ------------------------------------------------------------------
    # Simulation worker
    # ------------------------------------------------------------------
    def start_simulation(self) -> str:
        with self._lock:
            if not self.project_path or not self.plan_file or not self.plan_name:
                raise RuntimeError("Abra um projeto e selecione um plano antes de simular.")
            if self._running:
                return "Já existe uma simulação em execução. Novas alterações podem ser enfileiradas."
            if self.plan_text is None:
                raise RuntimeError("O conteúdo do plano não está carregado.")
            # Cada acionamento do botão representa um novo cenário a executar.
            self._pending_snapshots.append(self.plan_text)
            self._running = True
            self._accept_queue = True
            self.RV = False
            self._closing = False
            self._worker_thread = threading.Thread(
                target=self._simulation_worker,
                name="HEC-RAS-Simulation-Worker",
                daemon=True,
            )
            self.log("Execução iniciada. As simulações serão processadas sequencialmente.")
            self._worker_thread.start()
        return "SIMULAÇÃO INICIADA"

    def run_simulation_test_threading(self):
        """Alias para compatibilidade com a GUI anterior."""
        return self.start_simulation()

    @staticmethod
    def _unpack_compute_result(result: Any) -> tuple[Any, Any, Any, Any]:
        if isinstance(result, (tuple, list)):
            values = list(result) + [None] * (4 - len(result))
            return values[0], values[1], values[2], values[3]
        return result, None, None, None

    def _simulation_worker(self) -> None:
        assert pythoncom is not None
        simulation_controller = None
        pythoncom.CoInitialize()
        try:
            simulation_controller = self._dynamic_dispatch(self.clsid)
            simulation_controller.Project_Open(self.project_path)

            run_number = 0
            while True:
                with self._lock:
                    if not self._pending_snapshots:
                        self._accept_queue = False
                        break
                    snapshot = self._pending_snapshots.pop(0)
                    self.started_count += 1
                    run_number = self.started_count

                self.log(f"[SIMULAÇÃO {run_number}] Preparando arquivo do plano...")
                self._write_plan(self.plan_file, snapshot)
                simulation_controller.Plan_SetCurrent(self.plan_name)
                simulation_controller.Project_Save()

                self.log(f"[SIMULAÇÃO {run_number}] Executando Compute_CurrentPlan...")
                simulation_controller.Compute_ShowComputationWindow()
                result = simulation_controller.Compute_CurrentPlan(None, None, True)
                rv, nmsg, tabmsg, block = self._unpack_compute_result(result)
                self.last_result = result
                if isinstance(rv, str):
                    self.RV = rv.strip().casefold() in {"true", "1", "yes", "success"}
                else:
                    self.RV = bool(rv)

                self.log(f"[SIMULAÇÃO {run_number}] Retorno RAS: {rv}")
                if nmsg is not None:
                    self.log(f"[SIMULAÇÃO {run_number}] Mensagens: {nmsg}")
                if tabmsg is not None:
                    self.log(f"[SIMULAÇÃO {run_number}] Tabela de mensagens: {tabmsg}")
                if block is not None:
                    self.log(f"[SIMULAÇÃO {run_number}] Status de bloqueio: {block}")

                with self._lock:
                    if self.RV:
                        self.completed_count += 1
                        self.log(f"[SIMULAÇÃO {run_number}] Concluída.")
                        self.open_3d_viewer()
                    else:
                        self.failed_count += 1
                        self.log(
                            f"[SIMULAÇÃO {run_number}] O HEC-RAS retornou estado falso; "
                            "verifique o arquivo de mensagens/log do projeto."
                        )
                        # Não inicia snapshots subsequentes automaticamente após falha.
                        self._accept_queue = False
                        break

        except Exception as exc:
            self.failed_count += 1
            self.RV = False
            with self._lock:
                self._accept_queue = False
            self.log(f"ERRO DURANTE A SIMULAÇÃO: {type(exc).__name__}: {exc}")
        finally:
            if simulation_controller is not None:
                try:
                    simulation_controller.QuitRas()
                    self.log("Instância COM da simulação encerrada.")
                except Exception as exc:
                    self.log(f"Aviso ao encerrar a instância do HEC-RAS: {exc}")
                simulation_controller = None
            pythoncom.CoUninitialize()
            with self._lock:
                self._accept_queue = False
                self._running = False
            self.log(
                f"Fila finalizada. Concluídas: {self.completed_count}; "
                f"falhas: {self.failed_count}; pendentes: {self.queued_count}."
            )

    def _read_rasmap_extent(self, rasmap_path: Path) -> str:
        """Tenta extrair o CurrentViewExtent salvo no arquivo .rasmap."""
        try:
            tree = ET.parse(rasmap_path)
            root = tree.getroot()
            elem = root.find(".//CurrentViewExtent")
            if elem is not None and elem.text and elem.text.strip():
                return elem.text.strip()
        except Exception as exc:
            self.log(f"Aviso ao ler extent do .rasmap: {exc}")
        return "0,0;0,0"

    def open_3d_viewer(
            self,
            viewer_exe: str = r"E:\RAS3DViewer.exe",
            lod: str = "High",
            profile_index: int = 0,
            map_type: str = "Depth",
            extent: Optional[str] = None,
    ) -> subprocess.Popen:
        """Abre o RAS3DViewer para o plano atual sem travar a interface."""
        if not self.project_path or not self.plan_file:
            raise RuntimeError("Abra um projeto e selecione um plano antes de abrir o 3D Viewer.")

        exe_path = Path(viewer_exe)
        if not exe_path.is_file():
            raise FileNotFoundError(f"Executável do 3D Viewer não encontrado: {exe_path}")

        hdf_path = Path(f"{self.plan_file}.hdf")
        rasmap_path = Path(self.project_path).with_suffix(".rasmap")

        if not hdf_path.is_file():
            raise FileNotFoundError(f"Arquivo HDF do plano não encontrado: {hdf_path}")
        if not rasmap_path.is_file():
            raise FileNotFoundError(f"Arquivo .rasmap não encontrado: {rasmap_path}")

        view_extent = extent or self._read_rasmap_extent(rasmap_path)

        cmd = [
            str(exe_path),
            str(hdf_path),
            str(rasmap_path),
            view_extent,
            str(lod),
            str(profile_index),
            str(map_type),
        ]

        self.log(f"Abrindo 3D Viewer ({map_type}, LOD={lod}, perfil={profile_index})...")
        return subprocess.Popen(cmd)
    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------
    def end_hec(self) -> None:
        """Fecha a instância principal, somente quando não há simulação ativa."""
        if self.running:
            raise RuntimeError(
                "Há uma simulação em execução. Aguarde a conclusão antes de fechar o HEC-RAS."
            )
        if self.hec is not None:
            try:
                self.hec.QuitRas()
                self.log("Instância principal do HEC-RAS encerrada.")
            except Exception as exc:
                self.log(f"Aviso ao encerrar HEC-RAS: {exc}")
            finally:
                self.hec = None
        if self._main_com_initialized and pythoncom is not None:
            try:
                pythoncom.CoUninitialize()
            finally:
                self._main_com_initialized = False
