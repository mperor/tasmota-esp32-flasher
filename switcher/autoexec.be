# Three pages served by Tasmota:
#   /switcher  one button for relay 1
#   /climate   DHT11 temperature and humidity with a 24-hour chart
#   /color     color and brightness of an RGB light
# Tasmota runs this file at startup. It needs switcher.html, climate.html and color.html
# next to it.

import webserver
import json
import light

class Switcher
  static var HISTORY_SIZE = 288   # 24 hours, one measurement every 5 minutes
  var history                     # [UTC time, temperature, humidity], lost on restart
  var next_record                 # UTC time of the next measurement to save

  def init()
    self.history = []
    self.next_record = 0
  end

  # Saves the first measurement as soon as the clock and the sensor are ready.
  def every_second()
    var time = tasmota.rtc()["utc"]
    if time < 1700000000 || time < self.next_record return end   # Clock not set, or too early
    self.next_record = time + (self.record(time) ? 300 : 10)
  end

  def web_add_handler()
    webserver.on("/switcher", / -> self.page("switcher.html"), webserver.HTTP_GET)
    webserver.on("/switcher/state", / -> self.get_state(), webserver.HTTP_GET)
    webserver.on("/switcher/state", / -> self.post_state(), webserver.HTTP_POST)
    webserver.on("/climate", / -> self.page("climate.html"), webserver.HTTP_GET)
    webserver.on("/climate/data", / -> self.get_climate(), webserver.HTTP_GET)
    webserver.on("/color", / -> self.page("color.html"), webserver.HTTP_GET)
    webserver.on("/color/state", / -> self.get_color(), webserver.HTTP_GET)
    webserver.on("/color/state", / -> self.post_color(), webserver.HTTP_POST)
  end

  # Adds buttons to the Tasmota main page.
  def web_add_main_button()
    webserver.content_send("<p></p><form action='/switcher' method='get'><button>Online Switcher</button></form>")
    webserver.content_send("<p></p><form action='/climate' method='get'><button>Humidity Temperature</button></form>")
    webserver.content_send("<p></p><form action='/color' method='get'><button>Online Color</button></form>")
  end

  # Returns [temperature, humidity], or nil without a working DHT11.
  def measure()
    var sensors = json.load(tasmota.read_sensors())
    if !isinstance(sensors, map) return nil end
    var dht = sensors.find("DHT11")
    if !isinstance(dht, map) return nil end
    var temperature = dht.find("Temperature")
    var humidity = dht.find("Humidity")
    if temperature == nil || humidity == nil return nil end
    return [temperature, humidity]
  end

  def record(time)
    var now = self.measure()
    if now == nil return false end
    self.history.push([time, now[0], now[1]])
    if size(self.history) > self.HISTORY_SIZE self.history.remove(0) end
    return true
  end

  # The pages hold no data, so they open without the checks used below.
  def page(name)
    var file = open(name, "r")
    var html = file.read()
    file.close()
    webserver.content_open(200, "text/html")
    webserver.content_send(html)
    webserver.content_close()
  end

  # check_privileged_access() enforces the Tasmota web password and accepts only
  # requests coming from the board's own pages. It answers rejected ones itself.
  def get_state()
    if !webserver.check_privileged_access() return end
    self.send_state()
  end

  def post_state()
    if !webserver.check_privileged_access() return end
    if webserver.has_arg("on") && size(tasmota.get_power()) > 0
      tasmota.set_power(0, webserver.arg("on") == "1")
    end
    self.send_state()
  end

  def send_state()
    var power = tasmota.get_power()
    webserver.content_open(200, "application/json")
    webserver.content_send(json.dump({"switchOn": size(power) > 0 ? power[0] : nil}))
    webserver.content_close()
  end

  def get_climate()
    if !webserver.check_privileged_access() return end
    webserver.content_open(200, "application/json")
    webserver.content_send('{"now":' + json.dump(self.measure()) + ',"history":[')
    var separator = ""
    for row : self.history
      webserver.content_send(separator + json.dump(row))
      separator = ","
    end
    webserver.content_send("]}")
    webserver.content_close()
  end

  # Returns the RGB light state, or nil without an RGB light.
  def color()
    var state = light.get()
    if !isinstance(state, map) || !state.contains("hue") return nil end
    return {
      "on": state["power"],
      "hue": state["hue"],
      "sat": tasmota.scale_uint(state["sat"], 0, 255, 0, 100),
      "bri": tasmota.scale_uint(state["bri"], 0, 255, 0, 100)
    }
  end

  def get_color()
    if !webserver.check_privileged_access() return end
    self.send_color()
  end

  # Takes either on=0, or hue (0-359) with sat and bri (0-100), which also turns the light on.
  def post_color()
    if !webserver.check_privileged_access() return end
    if self.color() != nil
      if webserver.arg("on") == "0"
        light.set({"power": false})
      elif webserver.has_arg("hue") && webserver.has_arg("sat") && webserver.has_arg("bri")
        # A running color effect would replace the chosen color.
        var scheme = tasmota.cmd("Scheme", true)
        if isinstance(scheme, map) && scheme.find("Scheme", 0) != 0 tasmota.cmd("Scheme 0", true) end
        # int() keeps anything but numbers out of the command.
        tasmota.cmd(format("HSBColor %d,%d,%d", int(webserver.arg("hue")),
          int(webserver.arg("sat")), int(webserver.arg("bri"))), true)
      end
    end
    self.send_color()
  end

  def send_color()
    webserver.content_open(200, "application/json")
    webserver.content_send(json.dump(self.color()))
    webserver.content_close()
  end
end

tasmota.add_driver(Switcher())
