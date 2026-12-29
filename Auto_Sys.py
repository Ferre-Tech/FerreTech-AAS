import time
import asyncio
import os
import logging

from logging import Logger

from random import randint
from pythonosc.dispatcher import Dispatcher
from pythonosc.osc_server import AsyncIOOSCUDPServer
from pathlib import Path
from Resources.as_config import AS_Config, AS_Object
from Resources.constants import DEBUG, callback, VERSION, UI_HEADER_TEMPLATE, LOG_FORMAT

from Resources.loadfile import load_config, check_for_config, list_configs
from Resources.ui import redraw_ui, print_to_ui, set_ui_header, clear_ui, update_current_arousal
from Resources.config_tool import config_tool

#OSCQuery imports
from pythonoscquery.shared.osc_address_space import OSCAddressSpace
from pythonoscquery.shared.osc_path_node import OSCPathNode
from pythonoscquery.shared.osc_access import OSCAccess
from Resources.pythonoscquery.osc_query_service_async import OSCQueryServiceAsync
from pythonoscquery.osc_query_browser import OSCQueryBrowser
from pythonoscquery.osc_query_client import OSCQueryClient
from pythonoscquery.pythonosc_callback_wrapper import map_node


#OSC Server and client details
serverIp = "127.0.0.1"
serverPort = 9010

vrcIp = "127.0.0.1"
vrcPort = 9000

line_limit = 25
version = VERSION
filepath = ""

logger = logging.getLogger(__name__)

#Global functions

#Touch timeout for flagging function
def timeout(last_touch: float, timeout: float) -> bool:
    end_time = last_touch + timeout
    if time.time() > end_time:
        return True
    return False
    
#Configuration for each specific set of bits.
def config_bits(bits_select, config, vrchat:OSCQueryClient, osc_address_space:OSCAddressSpace) -> object:
    
    if DEBUG is True:
        print(config)
    
    name = config['name']
    arousal_messages = config['arousal_parameters']
    multi_message = config['split_arousal']
    try:
        decay = config['arousal_decay']
    except:
        decay = 0.001
    try:
        base_gain = config['base_arousal_increase']
    except:
        base_gain = 0.2
    try:
        tmp = config['touch_timeout']
        timeout = tmp.split(",")
        timeout[0] = timeout[0].strip()
        timeout[1] = timeout[1].strip()
    except:
        timeout = 45

    multi_message = ("true" in multi_message.lower())
        
    split_param_start = float(config['split_param_start'])
    if "," in arousal_messages:
        tmp = []
        for msg in arousal_messages.split(","):
            tmp.append(msg.strip())
        arousal_messages = tmp 
    else:
        arousal_messages = [arousal_messages]
    
    if DEBUG is True:
        print(f"Arousal messages: {arousal_messages}")

    vrc_node = vrchat.query_node('/avatar')
    vrc_host = vrchat.get_host_info()
    
    new_bits = AS_Config(
        name, 
        bits_select.dispatcher, 
        vrc_node,
        osc_address_space,
        arousal_messages, 
        split_param_start, 
        multi_message,
        base_arousal_increase=base_gain, 
        arousal_decay=decay, 
        arousal_timeout=timeout,
        vrc_host=vrc_host,
        )
    #check each parameter for a valid value. Prior issues were had with users removing placeholder values
    if config['pre'] != "" or config['pre'] != None:
        new_bits.add_parameter("pre", config['pre'])
    else:
        new_bits.add_parameter("pre", "")
    if config['sps'] != "" or config['sps'] != None:
        new_bits.add_parameter("sps", config['sps'])
    else:
        new_bits.add_parameter("pre", "")
    if config['aroused'] != "" or config['aroused'] != None:
        new_bits.add_parameter("aroused", config['aroused'])
    else:
            new_bits.add_parameter("pre", "")
    if config['erect'] != "" or config['erect'] != None:
        new_bits.add_parameter("erect", config['erect'])
    else:
            new_bits.add_parameter("pre", "")
    if config['throb'] != "" or config['throb'] != None:
        new_bits.add_parameter("throb", config['throb'])
    else:
            new_bits.add_parameter("pre", "")
    try:
        new_bits.pre[0] = float(config['pre_start'])
    except:
        new_bits.pre[0] = 1.5
    try:
        new_bits.throb[0] = float(config['throb_start'])
    except:
        new_bits.throb[0] = 1.5
    try:
        new_bits.sps[0] = float(config['sps_start'])
    except:
        new_bits.sps[0] = 0.8

    i = 0 #int for plug id association to enable per-zone toggling
    
    print_to_ui("Toggle zones in the Toggles menu with the following IDs:")
    for item in config:
        if "/avatar/parameters/" in item:
            if DEBUG is True:
                print(f"{item} : {config[item]}")

            msg_list:list = item.split("/")
            name:str = msg_list[-1]

            new_touch:object = None
            dispatcher:Dispatcher = new_bits.dispatcher

            if name not in new_bits.zone_dict:
                new_bits.zone_dict[name] = new_touch

            else:
                new_touch = new_bits.zone_dict[name]
            msg_end = len(item) - len(name)
            preamble = item[0:msg_end]
            new_touch = AS_Object(name, dispatcher, vrc_node, preamble, osc_address_space, id=i)
            match config[item]:
                case callback.VELOCITY.value: #Default plug setup
                    new_touch.type = "Plug"
                case callback.TOUCH.value: #For now, touch zones are always on
                    new_touch.type = "Touchzone"
                case callback.HOLE.value: #Default socket setup
                    new_touch.type = "Hole"
                case callback.RING.value: #For now, rings are always on
                    new_touch.type = "Ring"

            if new_touch.node:
                print_to_ui(f"Added {new_touch.name} as {new_touch.type} with toggle ID: {i}")
                new_bits.zone_dict[name] = new_touch
                i += 1

    new_bits.id = bits_select.id
    new_bits.active = bits_select.active
    new_bits.changed = False

    del bits_select

    return new_bits

def first_load() -> bool:
    logger.info("Checking configs")
    #Check and see if any configs exist, if not, return false and wait for a new config to be created
    avail_configs = os.listdir(os.path.join(filepath, "Avatars"))
    logger.info(f"{len(avail_configs)} found")
    if len(avail_configs) == 0:
        return False
    
    #List the IDs for each specific config
    list_configs(os.path.join(filepath, "Avatars"))
    
    print_to_ui("\nAwaiting connection")

    return True

def change_arousal(zone: AS_Object, base_arousal_gain: float):
    return float(base_arousal_gain) * float(zone.get_arousal_val())

def generic_callback(address: str, *args, **kwargs):
    logger.debug(f"Generic handler called {address} and {args}")
    if DEBUG is True:
        print_to_ui(f"Generic handler called {address} and {args}")


async def get_values(vrchat: OSCQueryClient, vr_bits: AS_Config):
    try:
        vr_bits.vrc_node = vrchat.query_node("/avatar")
    except ConnectionResetError as e:
        print_to_ui(e)
        return -1
    except ValueError:
        return
    node:OSCPathNode = vr_bits.vrc_node.find_subnode("/avatar/parameters/arousalsys")
    if node is None:
        return
    if vr_bits.active != node.find_subnode("/avatar/parameters/arousalsys/activate").value[0]:
        vr_bits.active = node.find_subnode("/avatar/parameters/arousalsys/activate").value[0]
        vr_bits.activate_callback("", vr_bits.active)
    if node.find_subnode("/avatar/parameters/arousalsys/reset").value[0]:
        vr_bits.reset_callback("", True)
    
    min_val: float = node.find_subnode("/avatar/parameters/arousalsys/min_val").value[0]
    if min_val is not None:
        vr_bits.set_min_val("", min_val)
    vr_bits.changed = node.find_subnode("/avatar/parameters/arousalsys/reload").value[0]
    for item in vr_bits.zone_dict:
        vr_bits.zone_dict[item].enabled = node.find_subnode(f"/avatar/parameters/arousalsys/toggle/{vr_bits.zone_dict[item].id}").value[0]

    for zone in vr_bits.zone_dict:
        current_node = vr_bits.vrc_node.find_subnode(f"{vr_bits.zone_dict[zone].node.full_path}")
        for child in current_node.contents:
            if (f"{current_node.full_path}/TouchSelf" == child.full_path or 
            f"{current_node.full_path}/TouchOthers" == child.full_path or
            f"{current_node.full_path}/DepthOthers" == child.full_path or
            f"{current_node.full_path}/DepthSelf" == child.full_path or
            f"{current_node.full_path}/FrotOthers" == child.full_path
            ):
                if child.type[0] != float:
                    continue
                else:
                    vr_bits.zone_dict[zone].filter_callback(child.full_path, child.value[0])

#Main async loop
async def arousalloop(dispatcher:Dispatcher, osc_address_space:OSCAddressSpace, oscqs: OSCQueryBrowser):
    
    #Make a default class to track the change of bit state
    vr_bits = AS_Config("None", dispatcher, None, osc_address_space)
    start_time = time.time()
    vrchat: OSCQueryClient = None
    first_load()
    #Hold in loop until id value assigned
    browser = OSCQueryBrowser()
    while not vrchat:
        await asyncio.sleep(1.0)  # Wait for discovery
        if browser:
            for service_info in browser.get_discovered_oscquery():
                if service_info is None:
                    continue
                client = OSCQueryClient(service_info)
                try:
                    host_info = client.get_host_info()
                except:
                    host_info = None
                if host_info is None:
                    continue
                elif "VRChat-Client" in host_info.name and host_info is not None:
                    vrchat = client
                    print_to_ui(f"Found OSC Host: {host_info.name} with ip {host_info.osc_ip}:{host_info.osc_port}")
                    await oscqs.stop()
    del browser

    while vr_bits.id == "":
        vrc_node: OSCPathNode = None
        try:
            vrc_node = vrchat.query_node("/avatar") #Query VRC for current avatar ID
            logger.info(f"Querying VRChat node. Recieved: {vrc_node}")
        except:
            logger.debug("No valid node yet")
            if DEBUG is True:
                print("No valid node yet")
        if vrc_node:
            node = vrc_node.find_subnode('/avatar/change')
            if node:
                vr_bits.id = node.value[0]
        if config_tool(vr_bits.id) is False:
            vr_bits.id = ""
            await asyncio.sleep(10.0)

    #Make a new object with specific configs.
    av_config = None
    for config in os.listdir(os.path.join(filepath,"Avatars")):
        with open(config, "r") as file:
            if str(vr_bits.id) in file.readline():
                av_config = config
                break

    if av_config == None:
        vr_bits.id = ""

    vr_bits = config_bits(vr_bits, load_config(av_config), vrchat, osc_address_space)
    
    while True: #Program Async Main
        #Update all values from VRChat per loop. Holdover until websockets get implemented in OSCQuery (given the age of the last commit, might be a while)
        #if await get_values(vrchat, vr_bits) == -1:
        #    vr_bits.changed = True
        #    vr_bits.id = ""
        #    vrchat = None

        if vr_bits.active is True and vr_bits.changed is False:
            

            #For each defined plug/socket/touchzone check its delta change and return its multiplier
            # Tested with time smoothing and the await seems to be good enough for smooth changes
            for zone in vr_bits.zone_dict:
                zone_obj = vr_bits.zone_dict[zone]
                if zone_obj.enabled is False: #If disabled by user, skip!
                    continue
                if time.time() > start_time + 0.1:
                    change = change_arousal(zone_obj, vr_bits.arousal_increase)
                    if change > 0.005:
                            vr_bits.arousal += change
                            vr_bits.last_touch = time.time()
                    #If not touched, remove stale values (to better track the change since last check)
                    if zone_obj.get_pos_list_len() > 0:
                        zone_obj.decay_pos_list()
            
            #latch states
            if vr_bits.arousal > vr_bits.pre[0] and vr_bits.pre[1] is False: #enable dripping after a certain threshold. Single fire
                vr_bits.pre[1] = True
                vr_bits.send_message(vr_bits.get_message("pre"), True)
            if vr_bits.arousal > vr_bits.throb[0] and vr_bits.throb[1] is False: #enable throbbing after a certain threshold. Single fire
                vr_bits.throb[1] = True
                vr_bits.send_message(vr_bits.get_message("throb"), True)
            if vr_bits.arousal > vr_bits.sps[0] and vr_bits.sps[1] is False:
                vr_bits.sps[1] = True
                vr_bits.send_message(vr_bits.get_message("sps"), True)

            #timeouts
            if vr_bits.arousal > vr_bits.min_val and vr_bits.arousal < 1.0 and timeout(float(vr_bits.last_touch), float(vr_bits.timeout[0])) and time.time() > start_time + 0.1:
                vr_bits.flagging()
                start_time = time.time()
            elif vr_bits.arousal > 1 and timeout(float(vr_bits.last_touch), float(vr_bits.timeout[1]) * 2) and time.time() > start_time + 0.1:
                vr_bits.flagging()
                start_time = time.time()

            if vr_bits.arousal > 2.0:
                vr_bits.arousal = 2.0
            
            if round(vr_bits.arousal, 2) % 0.01 <= 0.01 and vr_bits.arousal > 0.0:
                update_current_arousal(round(vr_bits.arousal, 2))

            if vr_bits.arousal < vr_bits.min_val:
                vr_bits.arousal = vr_bits.min_val

            vr_bits.send_arousal()
        
        #Watch for bit value change (avatar change generally)
        if vr_bits.changed is True:
            
            clear_ui()
            list_configs(os.path.join(filepath, "Avatars"))

            if vrchat is None:
                print_to_ui("Awaiting Connection...")
                browser = OSCQueryBrowser()
                while not vrchat:
                    await asyncio.sleep(1.0)  # Wait for discovery
                    if browser:
                        for service_info in browser.get_discovered_oscquery():
                            if service_info is None:
                                continue
                            client = OSCQueryClient(service_info)
                            host_info = client.get_host_info()
                            if host_info is None:
                                continue
                            elif "VRChat-Client" in host_info.name and host_info is not None:
                                vrchat = client
                                print_to_ui(f"Found OSC Host: {host_info.name} with ip {host_info.osc_ip}:{host_info.osc_port}")
                                await oscqs.stop()
                    del browser

            while vr_bits.id == "":
                vr_bits.id = vrc_node.find_subnode('/avatar/change').value[0]
                await asyncio.sleep(1)
            
            #Make a new class with updated messaging if the file exists and has OSCGB messages
            if config_tool(vr_bits.id):
                av_config = None
                for config in os.listdir(os.path.join(filepath,"Avatars")):
                    with open(config, "r") as file:
                        if vr_bits.id in file.readline():
                            av_config = config
                            file.close
                            break
                if av_config != None:
                    vr_bits = config_bits(vr_bits, load_config(av_config), vrchat, osc_address_space)
                else:
                    vr_bits.id = ""
            else: #No file exists or file would have no messages. Ignoring and looping until next change
                vr_bits.changed = False
                vr_bits = AS_Config("None", dispatcher)
                list_configs(os.path.join(filepath, "Avatars"))

            
        await asyncio.sleep(0.01) #Sleep to allow OSC to listen for updates 

#Main OSC Async loop - Listens in between main loop runs
#Create the dispatcher for OSC messages and hand it off to the async loop
async def main():
    try:
        dispatcher = Dispatcher()

        global filepath
        if os.name == 'nt':
            filepath = os.path.join(Path.home(), 'AppData\\Roaming\\FerreTech')
        else:
            filepath = os.path.join(Path.home(), 'Documents/FerreTech')

        #Whether the config file exists or not, look for the file to try and read the server config
        try:
            global serverIp
            global serverPort
            global vrcIp
            global vrcPort
     
            #Start logging
            level = logging.INFO
            if DEBUG:
                level = logging.DEBUG
            logging.basicConfig(filename=(os.path.join(filepath, "Ferretech_AAS.log")), level=level, format=LOG_FORMAT)
            logger.info(f"Initializing FerreTech AAS - Current version {VERSION}")
            check_for_config()

            with open(os.path.join(filepath, 'ASConfig.cfg')) as f:
                for line in f:
                    x = line.rstrip("\n")
                    if "serverIp" in line:
                        x = x.split("= ")
                        serverIp = x[1]
                    if "serverPort" in line:
                        x = x.split("= ")
                        serverPort = int(x[1])
            f.close()
        except OSError as e:
            logger.DEBUG(f"FileError: {e}")
            if DEBUG is True:
                print(e)
                print("We tried, no file exists or something went wrong")
        
        #assign a random port and check it
        serverPort = randint(14000, 20000)
        oscPort = serverPort + 10
        
        osc_address_space = OSCAddressSpace()
        osc_address_space.add_node(OSCPathNode("/avatar",OSCAccess.NO_VALUE,None))

        oscqs = None
        while oscqs == None:
            try: #Try to make an OSCQuery server with the random ports; try again with new ports if it doesn't work
                logger.info(f"Server details: IP - {serverIp} Port - {serverPort} OSC Port - {oscPort}")
                oscqs = OSCQueryServiceAsync(
                    osc_address_space, "FerreTech-AAS", serverPort, oscPort, serverIp
                )
                await oscqs.start()
                server_thread = asyncio.get_event_loop()
                server = AsyncIOOSCUDPServer((serverIp, oscPort), dispatcher, server_thread)
                transport, protocol = await server.create_serve_endpoint()
            except:
                logger.warning(f"Failed to bind to {serverPort}:{oscPort}")
                print_to_ui(f"Ports {serverPort}:{oscPort} held, trying again")
                server_thread.stop()
                serverPort = randint(14000, 20000)
                oscPort = serverPort + 10
                await oscqs.stop()
                oscqs = None
        set_ui_header(UI_HEADER_TEMPLATE.format(VERSION, oscPort, serverPort))
        redraw_ui()

        await arousalloop(dispatcher, osc_address_space, oscqs) #start main loop
    except asyncio.CancelledError:
        logger.info("Stopping threads")
        await oscqs.stop()
        await server_thread.stop()


try:
    asyncio.run(main())
except Exception as e:
    logger.critical(e)
    logger.critical("Exiting due to error")
    print(e)
    print("Exiting due to error. Press enter to continue...")
    input()
    raise SystemExit(1)
except OSError as e:
    logger.critical(e)
    logger.critical("Exiting due to error")
    print(e)
    print("Exiting due to error. Press enter to continue...")
    input()
    raise SystemExit(1)
except KeyboardInterrupt:
    logger.info("Exiting program")
    print("Exiting...")
    raise SystemExit(0)
