from pythonosc.dispatcher import Dispatcher
from pythonosc import udp_client
from enum import Enum
from Resources.ui import print_to_ui, redraw_ui, clear_ui
from Resources.constants import callback, DEBUG
import time

#OSCQuery imports
from pythonoscquery.shared.osc_address_space import OSCAddressSpace
from pythonoscquery.shared.osc_path_node import OSCPathNode
from pythonoscquery.shared.osc_access import OSCAccess
from pythonoscquery.shared.osc_host_info import OSCHostInfo
from pythonoscquery.pythonosc_callback_wrapper import map_node

import logging
from logging import Logger

logger = logging.getLogger(__name__)

#timers for use within callbacks
timer = time.time()
timer_debug = time.time()

def get_lowest_val(val_list: list, low_val: float):
    if val_list == []:
        return low_val
    val = val_list.pop()
    if val > low_val:
        get_lowest_val(val_list, low_val)
    elif val < low_val:
        get_lowest_val(val_list, val)
    get_lowest_val(val_list, low_val)

def get_highest_val(val_list: list, high_val: float):
    if val_list == []:
        return high_val
    val = val_list.pop()
    if val > high_val:
        get_highest_val(val_list, high_val)
    elif val < high_val:
        get_highest_val(val_list, val)
    get_highest_val(val_list, high_val)

#Class defines and holds most functions and OSC messaging in order to communicate with a connected VRC avatar as defined in a supplied config, selected via the class value *.bit
#Classes presently are built semi-immutable in order to maintain cleaner OSC messaging and to remove unecessary OSC listeners when a new one is made
class AS_Config:
    def __init__(self, 
                name: str, 
                dispatcher: Dispatcher, 
                vrc_node: OSCPathNode,
                osc_address_space: OSCAddressSpace,
                arousal_messages: list = [], 
                split_param_start: float = 1.0, 
                split_arousal_vals: bool = False, 
                base_arousal_increase: float = 0.05,
                arousal_decay: float = 0.001,
                arousal_timeout: list = [45,90],
                vrc_host: OSCHostInfo = None,
                ):
        self.name = name
        self.id = ""
        self.__parameters = {}
        self.__arousal_messages = arousal_messages
        self.active = False
        self.__start_val = split_param_start
        self.arousal = 0.0
        self.arousal_increase: float = float(base_arousal_increase)
        self.arousal_decay: float = float(arousal_decay)
        self.timeout:list = arousal_timeout
        self.pre: tuple = [1.5, False]
        self.sps: tuple = [0.8, False]
        self.throb: tuple = [1.5, False]
        self.last_touch = float("-inf")
        self.dispatcher: Dispatcher = dispatcher
        self.__split_arousal_val = split_arousal_vals
        self.vrc_host: OSCHostInfo = vrc_host
        if vrc_host:
            self._client = udp_client.SimpleUDPClient(vrc_host.osc_ip, vrc_host.osc_port)
        self.change = 0
        self.changed = False
        self.zone_dict: dict = {}
        self.min_val: float = 0.0
        self.vrc_node = vrc_node
        self.osc_address_space = osc_address_space
        if self.vrc_node: #map nodes for OSCQuery
            self.node = vrc_node.find_subnode(f"/avatar/parameters/arousalsys")
            map_node( #Probably not needed, but theoretically maps this node and all child nodes based on the VRC node
                vrc_node, 
                dispatcher, 
                self.generic_callback, 
                osc_address_space
            )
            #Map all the arousal system parameters
            map_node(
                self.node.find_subnode("/avatar/parameters/arousalsys/activate"), 
                self.dispatcher, 
                self.activate_callback, 
                osc_address_space
            )#mapping for activate value change
            self.active = self.node.find_subnode("/avatar/parameters/arousalsys/activate").value #grab the current state from VRChat
            map_node(
                self.node.find_subnode("/avatar/parameters/arousalsys/reset"), 
                self.dispatcher, 
                self.reset_callback, 
                osc_address_space
            ) #mapping for reset value change
            map_node(
                self.node.find_subnode("/avatar/parameters/arousalsys/min_val"), 
                self.dispatcher, 
                self.set_min_val, 
                osc_address_space
            ) #mapping for min value change
            self.min_val = self.node.find_subnode("/avatar/parameters/arousalsys/min_val").value #grab the current state from VRChat
            map_node(
                self.node.find_subnode("/avatar/parameters/arousalsys/reload"), 
                self.dispatcher, 
                self.reload_callback, 
                osc_address_space
            ) #mapping for reload value change
            map_node(
                vrc_node.find_subnode("/avatar/change"), 
                self.dispatcher, 
                self.id_select_callback, 
                osc_address_space
            ) #mapping for avatar ID change
    #end of init

    def __repr__(self):
        return f"Bits({self.name=}, {self.dispatcher=}"

    def cleanup(self):
        logger.debug(f"Removing mappings from dispatcher for {self.name}")
        if self.vrc_node: #Check that the VRC node exists to avoid errors during unmapping
            self.dispatcher.unmap("/avatar/parameters/arousalsys/activate", list(self.dispatcher.handlers_for_address("/avatar/parameters/arousalsys/activate"))[0])
            self.dispatcher.unmap("/avatar/parameters/arousalsys/reset", list(self.dispatcher.handlers_for_address("/avatar/parameters/arousalsys/reset"))[0])
            self.dispatcher.unmap("/avatar/parameters/arousalsys/min_val", list(self.dispatcher.handlers_for_address("/avatar/parameters/arousalsys/min_val"))[0])
            self.dispatcher.unmap("/avatar/parameters/arousalsys/reload", list(self.dispatcher.handlers_for_address("/avatar/parameters/arousalsys/reload"))[0])
            self.dispatcher.unmap("/avatar/change", list(self.dispatcher.handlers_for_address("/avatar/change"))[0])

        for child in self.zone_dict: #Clear all dispatcher mappings for all child nodes as well
            self.zone_dict[child].cleanup()

    #Callbacks section for OSC Messaging and cleaning up handlers

    def generic_callback(self, address: str, x: any) -> None: #Does literally nothing. Only here to map containers into osc_address_space
        logger.debug(f"Generic callback handled {address} with value {x}")

    #Enable and disable the system
    def activate_callback(self, address: str, activate: bool) -> None:
        if activate is True and self.active is False:
            print_to_ui("Arousal System activated")
        elif activate is False and self.active is True:
            print_to_ui("Arousal System deactivated")
        self.active = activate
    
    #Bit config select callback
    def id_select_callback(self, address: str, x: str) -> None:
        if self.osc_address_space.find_node(address).value and self.id != x:
            self.id = x
            self.changed = True
            logger.info(f"Avatar ID changed to {self.id}")

    #Reset arousal and all toggles
    def reset_callback(self, address: str, x: bool) -> None:
        if x is True:
            self.arousal = 0.0
            self.pre[1] = False
            self.throb[1] = False
            self.sps[1] = False
            self.send_message(self.get_message("pre"), False)
            self.send_message(self.get_message("sps"), False)
            self.send_message(self.get_message("throb"), False)

    #Reload current config
    def reload_callback(self, address: str, x: bool) -> None:
        if x is True:
            self.changed = True

    #Minimum arousal value
    def set_min_val(self, address: str, x: float) -> None:
        self.min_val = x
        if (self.arousal < self.min_val):
            self.arousal = self.min_val
    
    def add_parameter(self, param_key: int, param: str):
        self.__parameters[param_key] = param

    def get_message(self, parameter: str):
        logger.debug(f"param: {parameter}, /avatar/parameters/{self.__parameters[parameter]}")
        if DEBUG is True:
            print(f"Param: {parameter}, /avatar/parameters/{self.__parameters[parameter]}")
        return f"/avatar/parameters/{self.__parameters[parameter]}"

    def flagging(self):
        if self.arousal > 0.005:
            self.arousal -= self.arousal_decay
        
        if self.arousal < 1.5 and self.pre[1] is True:
            self.pre[1] = False
            self.send_message(self.get_message("pre"), False)
        if self.arousal < 1.5 and self.throb[1] is True:
            self.throb[1] = False
            self.send_message(self.get_message("throb"), False)
        if self.arousal < 0.8 and self.sps[1] is True:
            self.sps[1] = False
            self.send_message(self.get_message("sps"), False)

        if self.arousal < 0.005 and self.arousal >= 0.0: #reset everything
            self.pre[1] = False
            self.throb[1] = False
            self.sps[1] = False
            self.arousal = 0.0
            redraw_ui()

    def send_message(self, msg: str, val: any):
        logger.debug(f"Sent {msg}: {val}")
        self._client.send_message(msg, val)

    def send_arousal(self):
        arsl = self.arousal
        if arsl > 1.0: #To prevent value overrun on some menus, just set the value to 1 and use it for some messages
            arsl = 1.0
        if self.__split_arousal_val is True:
            sec_val = 0.0
            if DEBUG is True:
                print(f"{self.get_message(self.__arousal_messages[0])}, {self.arousal}")
            if self.arousal > self.__start_val:
                sec_val = float(self.arousal) - float(self.__start_val)
                self.node.find_subnode(self.get_message(self.__arousal_messages[1])).value = sec_val
            self.send_message(self.get_message(self.__arousal_messages[0]), arsl)
            self.send_message(self.get_message(self.__arousal_messages[1]), sec_val)
        else: #if Split values aren't being used, just send the same value to both
            for message in self.__arousal_messages:
                self.send_message(self.get_message(message), arsl)

#Object to hold each Touch zone, plug, or socket defined in the config file
class AS_Object():
    def __init__(self, name: str, dispatcher: Dispatcher, vrc_node: OSCPathNode, message_preamble: str, osc_address_space: OSCAddressSpace, type: callback = None, multiplier = 0.1, id = -1):
        self.enabled: bool = True
        self.id: int = int(id)
        self.name: str = name
        self.type: str = type
        self.last_pos: float = float("-inf")
        self.__pos_list: list = [0.0]
        self.multiplier: float = multiplier
        self.dispatcher = dispatcher
        self.osc_tree = osc_address_space

        #Create nodes and mapping in the OSC Address space for use with OSCQuery
        self.node = vrc_node.find_subnode(f"{message_preamble}{self.name}")
        for node in self.node.contents: #Set the nodes for magnitude; this is the value used for arousal increase
            if node:
                if "SenderVelocityMagnitude" in node.full_path:
                    map_node(
                        node, 
                        self.dispatcher, 
                        self.filter_callback, 
                        osc_address_space
                    )

    def __repr__(self):
        return f"{self.name}: {self.type=}, {self.dispatcher=}"

    def cleanup(self):
        logger.debug(f"Removing mappings from dispatcher for {self.name}")
        for child_node in self.node.contents:
            tmp = list(self.dispatcher.handlers_for_address(self.node.full_path))
            if len(tmp) > 0:
                self.dispatcher.unmap(self.node.full_path, tmp[0])
        self.dispatcher = None

    
    #Filters for all messages from OSCGB relevant to this specific SPS component. Further filtering and handling will be done from object functions per response
    def filter_callback(self, address: str, *args: any) -> None:
        global timer
        global timer_debug
        if len(args) < 1:
            return
        
        node = self.osc_tree.find_node(address)
        if node is None:
            return
        if time.time() > timer + 0.1:
            timer = time.time()
            if "_SenderVelocityMagnitude" in address:
                current_pos = round(args[0], 3)
                if current_pos < 0.002:
                    return
                if current_pos != self.last_pos:
                    self.__pos_list.append(current_pos)
                    self.last_pos = current_pos
                if len(self.__pos_list) > 25:
                    self.__pos_list.pop(0)

        print(end="")
        return

    #Allows enabling and disabling specific SPS items via some extra setup in the avatar menu
    def toggle_callback(self, address:str, x:bool) -> None:
        print(x)
        self.enabled = x
        if x is True:
            print_to_ui(f"Enabled {self.name}")
        else:
            print_to_ui(f"Disabled {self.name}")

    #returns the delta change between the largest change in the list
    def __get_delta_vel(self) -> float:
        if self.__pos_list == []:
            return 0.0

        val_list = self.__pos_list.copy()
        val_list.sort(reverse=True)
        high_val = val_list[0]
        if high_val > 1.0:
            high_val = 1.0
        low_val = val_list[-1]
        delta = high_val - low_val
        #print_to_ui(f"{high_val}:{low_val} - {delta}") #uncomment to see the high, low, and delta value before it is added to the position list
        return round(delta, 3)
    
    def get_arousal_val(self) -> float:
        return self.__get_delta_vel() * self.multiplier

    def get_pos_list_len(self) -> int:
        return len(self.__pos_list)
    
    def decay_pos_list(self) -> None:
        self.__pos_list.pop()