# Copyright 2014-present PlatformIO <contact@platformio.org>
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import json
import os
import sys

from platformio.public import PlatformBase


IS_WINDOWS = sys.platform.startswith("win")

class Nordicnrf52Platform(PlatformBase):

    def is_embedded(self):
        return True

    def configure_default_packages(self, variables, targets):
        upload_protocol = ""
        board = variables.get("board")
        frameworks = variables.get("pioframework", [])
        if board:
            upload_protocol = variables.get(
                "upload_protocol",
                self.board_config(board).get("upload.protocol", ""))

            if self.board_config(board).get("build.bsp.name",
                                            "nrf5") == "adafruit":
                self.frameworks["arduino"][
                    "package"] = "framework-arduinoadafruitnrf52"
                self.packages["framework-cmsis"]["optional"] = False
                self.packages["tool-adafruit-nrfutil"]["optional"] = False

            if "mbed" in frameworks:
                self.packages["toolchain-gccarmnoneeabi"]["version"] = "~1.90201.0"

            if "zephyr" in frameworks:
                for p in self.packages:
                    if p in ("tool-cmake", "tool-dtc", "tool-ninja"):
                        self.packages[p]["optional"] = False
                self.packages["toolchain-gccarmnoneeabi"]["version"] = "~1.140201.0"
                if not IS_WINDOWS:
                    self.packages["tool-gperf"]["optional"] = False

            if board in ("nano33ble", "nicla_sense_me"):
                self.packages["toolchain-gccarmnoneeabi"]["version"] = "~1.70201.0"
                self.frameworks["arduino"]["package"] = "framework-arduino-mbed"
                self.frameworks["arduino"][
                    "script"
                ] = "builder/frameworks/arduino/mbed-core/arduino-core-mbed.py"

        if set(["bootloader", "erase"]) & set(targets):
            self.packages["tool-nrfjprog"]["optional"] = False
        elif (upload_protocol and upload_protocol != "nrfjprog"
              and "tool-nrfjprog" in self.packages):
            del self.packages["tool-nrfjprog"]

        if upload_protocol == "renode":
            self.packages["tool-renode"]["type"] = "uploader"
            # "pio test" runs Renode without the "upload" target
            self.packages["tool-renode"]["optional"] = False

        # configure J-LINK tool
        jlink_conds = [
            "jlink" in variables.get(option, "")
            for option in ("upload_protocol", "debug_tool")
        ]
        if board:
            board_config = self.board_config(board)
            jlink_conds.extend([
                "jlink" in board_config.get(key, "")
                for key in ("debug.default_tools", "upload.protocol")
            ])
        jlink_pkgname = "tool-jlink"
        if not any(jlink_conds) and jlink_pkgname in self.packages:
            del self.packages[jlink_pkgname]

        return super().configure_default_packages(variables, targets)

    def get_boards(self, id_=None):
        result = super().get_boards(id_)
        if not result:
            return result
        if id_:
            return self._add_default_debug_tools(result)
        else:
            for key, value in result.items():
                result[key] = self._add_default_debug_tools(result[key])
        return result

    def _add_default_debug_tools(self, board):
        debug = board.manifest.get("debug", {})
        upload_protocols = board.manifest.get("upload", {}).get(
            "protocols", [])
        if "tools" not in debug:
            debug["tools"] = {}

        # J-Link / ST-Link / BlackMagic Probe
        for link in ("blackmagic", "jlink", "stlink", "cmsis-dap"):
            if link not in upload_protocols or link in debug['tools']:
                continue

            if link == "blackmagic":
                debug["tools"]["blackmagic"] = {
                    "hwids": [["0x1d50", "0x6018"]],
                    "require_debug_port": True
                }

            elif link == "jlink":
                assert debug.get("jlink_device"), (
                    "Missed J-Link Device ID for %s" % board.id)
                debug["tools"][link] = {
                    "server": {
                        "package": "tool-jlink",
                        "arguments": [
                            "-singlerun",
                            "-if", "SWD",
                            "-select", "USB",
                            "-device", debug.get("jlink_device"),
                            "-port", "2331"
                        ],
                        "executable": ("JLinkGDBServerCL.exe"
                                       if IS_WINDOWS else
                                       "JLinkGDBServer")
                    }
                }

            else:
                server_args = [
                    "-s", "$PACKAGE_DIR/openocd/scripts",
                    "-f", "interface/%s.cfg" % link
                ]
                if link == "stlink":
                    server_args.extend([
                        "-c",
                        "transport select swd; set WORKAREASIZE 0x4000"
                    ])
                server_args.extend(["-f", "target/nrf52.cfg"])
                debug["tools"][link] = {
                    "server": {
                        "package": "tool-openocd",
                        "executable": "bin/openocd",
                        "arguments": server_args
                    }
                }
                server_args.extend(debug.get("openocd_extra_args", []))

            debug["tools"][link]["onboard"] = link in debug.get("onboard_tools", [])
            debug["tools"][link]["default"] = link in debug.get("default_tools", [])

        # Renode, only for boards with a machine script in "misc/renode"
        if debug.get("renode_machine") and "renode" not in debug["tools"]:
            renode_script = os.path.join(
                self.get_dir(), "misc", "renode", debug.get("renode_machine"))
            debug["tools"]["renode"] = {
                "server": {
                    "package": "tool-renode",
                    "executable": "bin/renode",
                    "arguments": [
                        "--plain",
                        "--disable-xwt",
                        "-P", "-1",
                        # Renode needs a backslash before a space in a path
                        "-e", "include @%s" % renode_script.replace(" ", "\\ "),
                        "-e", "machine StartGdbServer 3333 True"
                    ],
                    "ready_pattern": "GDB server with all CPUs started on port"
                }
            }

        board.manifest['debug'] = debug
        return board

    def configure_debug_session(self, debug_config):
        if debug_config.speed:
            server_executable = (debug_config.server or {}).get("executable", "").lower()
            if "openocd" in server_executable:
                debug_config.server["arguments"].extend(
                    ["-c", "adapter speed %s" % debug_config.speed]
                )
            elif "jlink" in server_executable:
                debug_config.server["arguments"].extend(
                    ["-speed", debug_config.speed]
                )

    def get_test_command(self, project_config, env_name, program_path):
        section = "env:%s" % env_name
        board = self.board_config(project_config.get(section, "board"))
        if project_config.get(
            section, "upload_protocol", board.get("upload.protocol", "")
        ) != "renode":
            return None
        renode_tool = board.get("debug.tools", {}).get("renode")
        if not renode_tool:
            # the upload reports that Renode is not configured for the board
            return None
        server = renode_tool["server"]
        return [
            # the package is not installed yet when this is called before the build
            os.path.join(
                self.get_package_dir(server["package"]) or "", server["executable"]),
            # the same arguments as for debugging, without the GDB server at the end
            *server["arguments"][:-2],
            # Renode needs a backslash before a space in a path
            "-e", "sysbus LoadELF @%s" % program_path.replace(" ", "\\ "),
            "-e", "start"
        ]
