// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include <PythonAPI.h>

#include <boost/python/suite/indexing/vector_indexing_suite.hpp>

namespace carla {
namespace client {

  std::ostream &operator<<(std::ostream &out, const ActorList &actors) {
    return PrintList(out, actors);
  }

  std::ostream &operator<<(std::ostream &out, const World &world) {
    out << "World(id=" << world.GetId() << ')';
    return out;
  }

} // namespace client
} // namespace carla

namespace carla {
namespace rpc {

  std::ostream &operator<<(std::ostream &out, const EpisodeSettings &settings) {
    auto BoolToStr = [](bool b) { return b ? "True" : "False"; };
    out << "WorldSettings(synchronous_mode=" << BoolToStr(settings.synchronous_mode)
        << ",no_rendering_mode=" << BoolToStr(settings.no_rendering_mode)
        // fixed_delta_seconds is unset in variable time-step mode; .value()
        // threw std::bad_optional_access, so str(settings) was unusable on
        // any settings object that had not pinned the time step.
        << ",fixed_delta_seconds=";
    if (settings.fixed_delta_seconds.has_value()) {
      out << *settings.fixed_delta_seconds;
    } else {
      out << "None";
    }
    out << ",substepping=" << BoolToStr(settings.substepping)
        << ",max_substep_delta_time=" << settings.max_substep_delta_time
        << ",max_substeps=" << settings.max_substeps
        << ",max_culling_distance=" << settings.max_culling_distance
        << ",deterministic_ragdolls=" << BoolToStr(settings.deterministic_ragdolls)
        << ",adjust_signs_height_to_ground=" << BoolToStr(settings.adjust_signs_height_to_ground)
        << ",deterministic_collisions=" << BoolToStr(settings.deterministic_collisions)
        << ",snapshot_builder=" << (settings.snapshot_builder == SnapshotBuilderType::Whole ? "Whole" : "Delta") << ')';
    return out;
  }

  std::ostream &operator<<(std::ostream &out, const GnssSatellite &satellite) {
    out << "GnssSatellite(id=" << satellite.id
        << ", azimuth=" << std::to_string(satellite.azimuth)
        << ", elevation=" << std::to_string(satellite.elevation);
    if (satellite.by_direction) {
      out << ", range=" << std::to_string(satellite.range) << ')';
    } else {
      out << ", ecef=(" << std::to_string(satellite.ecef_x)
          << ", " << std::to_string(satellite.ecef_y)
          << ", " << std::to_string(satellite.ecef_z) << "))";
    }
    return out;
  }

  std::ostream &operator<<(std::ostream &out, const EnvironmentObject &environment_object) {
    out << "Mesh(id=" << environment_object.id << ", ";
    out << "name=" << environment_object.name << ", ";
    out << "transform=" << environment_object.transform << ", ";
    out << "bounding_box=" << environment_object.bounding_box << ")";
    return out;
  }

} // namespace rpc
} // namespace carla

// carla.MapLayer values are bit flags. The enum derives from int, so without
// these `A | B` gives a plain int, which load_world() and load_map_layer() do
// not accept. Anything but another MapLayer falls back to int arithmetic.
static boost::python::object MapLayerNotImplemented() {
  namespace py = boost::python;
  return py::object(py::handle<>(py::borrowed(Py_NotImplemented)));
}

template <typename Op>
static boost::python::object MapLayerBinary(
    carla::rpc::MapLayer self,
    const boost::python::object &other,
    Op op) {
  namespace cr = carla::rpc;
  boost::python::extract<cr::MapLayer> other_layer(other);
  if (!other_layer.check()) {
    return MapLayerNotImplemented();
  }
  const auto value = op(
      static_cast<cr::MapLayerType>(self),
      static_cast<cr::MapLayerType>(other_layer()));
  return boost::python::object(static_cast<cr::MapLayer>(value));
}

static boost::python::object MapLayerOr(carla::rpc::MapLayer self, const boost::python::object &other) {
  return MapLayerBinary(self, other, [](auto a, auto b) { return a | b; });
}

static boost::python::object MapLayerAnd(carla::rpc::MapLayer self, const boost::python::object &other) {
  return MapLayerBinary(self, other, [](auto a, auto b) { return a & b; });
}

static boost::python::object MapLayerXor(carla::rpc::MapLayer self, const boost::python::object &other) {
  return MapLayerBinary(self, other, [](auto a, auto b) { return a ^ b; });
}

static carla::rpc::MapLayer MapLayerInvert(carla::rpc::MapLayer self) {
  namespace cr = carla::rpc;
  return static_cast<cr::MapLayer>(
      static_cast<cr::MapLayerType>(cr::MapLayer::All) & ~static_cast<cr::MapLayerType>(self));
}

static auto WaitForTick(const carla::client::World &world, double seconds) {
  carla::PythonUtil::ReleaseGIL unlock;
  return world.WaitForTick(TimeDurationFromSeconds(seconds));
}

static size_t OnTick(carla::client::World &self, boost::python::object callback) {
  return self.OnTick(MakeCallback(std::move(callback)));
}

static auto Tick(carla::client::World &world, double seconds) {
  carla::PythonUtil::ReleaseGIL unlock;
  return world.Tick(TimeDurationFromSeconds(seconds));
}

static auto ApplySettings(carla::client::World &world, carla::rpc::EpisodeSettings settings, double seconds) {
  carla::PythonUtil::ReleaseGIL unlock;
  return world.ApplySettings(settings, TimeDurationFromSeconds(seconds));
}

static auto GetActorsById(carla::client::World &self, const boost::python::list &actor_ids) {
  std::vector<carla::ActorId> ids{
      boost::python::stl_input_iterator<carla::ActorId>(actor_ids),
      boost::python::stl_input_iterator<carla::ActorId>()};
  carla::PythonUtil::ReleaseGIL unlock;
  return self.GetActors(ids);
}

static void SpawnCustomMesh(
    carla::client::World &self,
    const boost::python::object &vertices,
    const boost::python::object &triangles,
    const std::string &material) {
  std::vector<float> verts{
      boost::python::stl_input_iterator<float>(vertices),
      boost::python::stl_input_iterator<float>()};
  std::vector<uint32_t> tris{
      boost::python::stl_input_iterator<uint32_t>(triangles),
      boost::python::stl_input_iterator<uint32_t>()};
  carla::PythonUtil::ReleaseGIL unlock;
  self.SpawnCustomMesh(verts, tris, material);
}

// set_sky_light_map(width, height, pixels, intensity, face_size): `pixels` is
// any contiguous buffer (bytes, bytearray, numpy array) of float32 linear RGB
// or RGBA, row-major, top row first, width*height*(3|4) values. See
// carla::client::World::SetSkyLightMap for the panorama convention.
static void SetSkyLightMap(
    carla::client::World &self,
    uint32_t width,
    uint32_t height,
    const boost::python::object &pixels,
    float intensity,
    int32_t face_size) {
  Py_buffer view;
  if (PyObject_GetBuffer(pixels.ptr(), &view, PyBUF_CONTIG_RO) != 0) {
    boost::python::throw_error_already_set();
  }
  const size_t n = size_t(width) * size_t(height);
  const size_t nfloats = size_t(view.len) / sizeof(float);
  size_t channels = 0;
  if (nfloats == 3u * n) channels = 3;
  else if (nfloats == 4u * n) channels = 4;
  if (channels == 0 || n == 0) {
    PyBuffer_Release(&view);
    PyErr_SetString(PyExc_ValueError,
        "set_sky_light_map: pixels must hold width*height*3 or width*height*4 float32 values");
    boost::python::throw_error_already_set();
  }
  carla::rpc::TextureFloatColor panorama(width, height);
  const float *src = static_cast<const float *>(view.buf);
  for (uint32_t y = 0u; y < height; ++y) {
    for (uint32_t x = 0u; x < width; ++x) {
      const float *p = src + channels * (size_t(y) * width + x);
      panorama.At(x, y) = carla::rpc::FloatColor(p[0], p[1], p[2], channels == 4 ? p[3] : 1.0f);
    }
  }
  PyBuffer_Release(&view);
  carla::PythonUtil::ReleaseGIL unlock;
  self.SetSkyLightMap(panorama, intensity, face_size);
}

static void SetSkyLightMapTexture(
    carla::client::World &self,
    const carla::rpc::TextureFloatColor &panorama,
    float intensity,
    int32_t face_size) {
  carla::PythonUtil::ReleaseGIL unlock;
  self.SetSkyLightMap(panorama, intensity, face_size);
}

static auto GetVehiclesLightStates(carla::client::World &self) {
  boost::python::dict dict;
  auto list = self.GetVehiclesLightStates();
  for (auto &vehicle : list) {
    dict[vehicle.first] = vehicle.second;
  }
  return dict;
}

static auto GetLevelBBs(const carla::client::World &self, uint8_t queried_tag) {
  boost::python::list result;
  for (const auto &bb : self.GetLevelBBs(queried_tag)) {
    result.append(bb);
  }
  return result;
}

static auto GetEnvironmentObjects(const carla::client::World &self, uint8_t queried_tag) {
  boost::python::list result;
  for (const auto &object : self.GetEnvironmentObjects(queried_tag)) {
    result.append(object);
  }
  return result;
}

// ~~ GNSS ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

/// carla.GnssSatellite(id, azimuth=None, elevation=None, ecef=None, range=20200e3): az/el in degrees or ECEF in metres.
static std::shared_ptr<carla::rpc::GnssSatellite> MakeGnssSatellite(
    const std::string &id,
    boost::python::object azimuth,
    boost::python::object elevation,
    boost::python::object ecef,
    double range) {
  namespace py = boost::python;
  const bool has_direction = !azimuth.is_none() || !elevation.is_none();
  if (has_direction == !ecef.is_none()) {
    PyErr_SetString(PyExc_ValueError,
        "GnssSatellite: give either azimuth and elevation, or ecef");
    py::throw_error_already_set();
  }
  if (has_direction) {
    if (azimuth.is_none() || elevation.is_none()) {
      PyErr_SetString(PyExc_ValueError, "GnssSatellite: azimuth and elevation go together");
      py::throw_error_already_set();
    }
    return std::make_shared<carla::rpc::GnssSatellite>(carla::rpc::GnssSatellite::FromDirection(
        id, py::extract<double>(azimuth), py::extract<double>(elevation), range));
  }
  py::extract<carla::geom::Vector3D> vector(ecef);
  if (vector.check()) {
    const carla::geom::Vector3D v = vector();
    return std::make_shared<carla::rpc::GnssSatellite>(
        carla::rpc::GnssSatellite::FromEcef(id, v.x, v.y, v.z));
  }
  if (py::len(ecef) != 3) {
    PyErr_SetString(PyExc_ValueError, "GnssSatellite: ecef needs three coordinates");
    py::throw_error_already_set();
  }
  return std::make_shared<carla::rpc::GnssSatellite>(carla::rpc::GnssSatellite::FromEcef(
      id, py::extract<double>(ecef[0]), py::extract<double>(ecef[1]), py::extract<double>(ecef[2])));
}

static boost::python::tuple GnssSatelliteEcef(const carla::rpc::GnssSatellite &self) {
  return boost::python::make_tuple(self.ecef_x, self.ecef_y, self.ecef_z);
}

/// A path, a path-like object or a list of them.
static size_t LoadGnssEphemeris(const carla::client::World &self, boost::python::object paths) {
  namespace py = boost::python;
  std::vector<std::string> files;
  const bool is_sequence = PyList_Check(paths.ptr()) || PyTuple_Check(paths.ptr());
  if (is_sequence) {
    for (py::ssize_t i = 0; i < py::len(paths); ++i) {
      files.push_back(py::extract<std::string>(py::str(paths[i])));
    }
  } else {
    files.push_back(py::extract<std::string>(py::str(paths)));
  }
  carla::PythonUtil::ReleaseGIL unlock;
  return self.LoadGnssEphemeris(files);
}

static void SetGnssSatellites(const carla::client::World &self, boost::python::object satellites) {
  namespace py = boost::python;
  std::vector<carla::rpc::GnssSatellite> list;
  for (py::ssize_t i = 0; i < py::len(satellites); ++i) {
    list.push_back(py::extract<carla::rpc::GnssSatellite>(satellites[i]));
  }
  carla::PythonUtil::ReleaseGIL unlock;
  self.SetGnssSatellites(list);
}

/// UTC POSIX seconds of a number, or of a datetime (naive ones are UTC).
static double ToUtcSeconds(boost::python::object value) {
  namespace py = boost::python;
  if (PyFloat_Check(value.ptr()) || PyLong_Check(value.ptr())) {
    return py::extract<double>(value);
  }
  py::object calendar = py::import("calendar");
  const double seconds = py::extract<double>(calendar.attr("timegm")(value.attr("utctimetuple")()));
  const double micro = py::extract<double>(value.attr("microsecond"));
  return seconds + micro * 1e-6;
}

static void SetGnssEpoch(const carla::client::World &self, boost::python::object epoch) {
  const double utc = ToUtcSeconds(epoch);
  carla::PythonUtil::ReleaseGIL unlock;
  self.SetGnssEpoch(utc);
}

/// The epoch as a naive UTC datetime.
static boost::python::object GetGnssEpoch(const carla::client::World &self) {
  namespace py = boost::python;
  double utc = 0.0;
  {
    carla::PythonUtil::ReleaseGIL unlock;
    utc = self.GetGnssEpoch();
  }
  py::object datetime = py::import("datetime");
  return datetime.attr("datetime")(1970, 1, 1) +
      datetime.attr("timedelta")(0, utc);
}

static void EnableEnvironmentObjects(
  carla::client::World &self,
  const boost::python::object& py_env_objects_ids,
  const bool enable ) {

  std::vector<uint64_t> env_objects_ids {
    boost::python::stl_input_iterator<uint64_t>(py_env_objects_ids),
    boost::python::stl_input_iterator<uint64_t>()
  };

  self.EnableEnvironmentObjects(env_objects_ids, enable);
}

void export_world() {
  using namespace boost::python;
  namespace cc = carla::client;
  namespace cg = carla::geom;
  namespace cr = carla::rpc;
  namespace csd = carla::sensor::data;

  class_<cc::Timestamp>("Timestamp")
    .def(init<size_t, double, double, double>(
        (arg("frame")=0u,
         arg("elapsed_seconds")=0.0,
         arg("delta_seconds")=0.0,
         arg("platform_timestamp")=0.0)))
    .def_readwrite("frame", &cc::Timestamp::frame)
    .def_readwrite("elapsed_seconds", &cc::Timestamp::elapsed_seconds)
    .def_readwrite("delta_seconds", &cc::Timestamp::delta_seconds)
    .def_readwrite("platform_timestamp", &cc::Timestamp::platform_timestamp)
    .def("__eq__", &cc::Timestamp::operator==)
    .def("__ne__", &cc::Timestamp::operator!=)
    .def(self_ns::str(self_ns::self))
  ;

  class_<cc::ActorList, std::shared_ptr<cc::ActorList>>("ActorList", no_init)
    .def("find", &cc::ActorList::Find, (arg("id")))
    .def("filter", &cc::ActorList::Filter, (arg("wildcard_pattern")))
    .def("__getitem__", &cc::ActorList::at)
    .def("__len__", &cc::ActorList::size)
    .def("__iter__", range(&cc::ActorList::begin, &cc::ActorList::end))
    .def(self_ns::str(self_ns::self))
  ;

  // Registered first: the WorldSettings constructor builds its Delta default at import.
  enum_<cr::SnapshotBuilderType>("SnapshotBuilderType")
    .value("Whole", cr::SnapshotBuilderType::Whole)
    .value("Delta", cr::SnapshotBuilderType::Delta)
  ;

  class_<cr::EpisodeSettings>("WorldSettings")
    .def(init<bool, bool, double, bool, double, int, float, bool, float, float, bool, bool, bool, cr::SnapshotBuilderType>(
        (arg("synchronous_mode")=false,
         arg("no_rendering_mode")=false,
         arg("fixed_delta_seconds")=0.0,
         arg("substepping")=true,
         arg("max_substep_delta_time")=0.01,
         arg("max_substeps")=10,
         arg("max_culling_distance")=0.0f,
         arg("deterministic_ragdolls")=false,
         arg("tile_stream_distance")=3000.f,
         arg("actor_active_distance")=2000.f,
         arg("spectator_as_ego")=true,
         arg("adjust_signs_height_to_ground")=false,
         arg("deterministic_collisions")=false,
         arg("snapshot_builder")=cr::SnapshotBuilderType::Delta)))
    .def_readwrite("synchronous_mode", &cr::EpisodeSettings::synchronous_mode)
    .def_readwrite("no_rendering_mode", &cr::EpisodeSettings::no_rendering_mode)
    .def_readwrite("substepping", &cr::EpisodeSettings::substepping)
    .def_readwrite("max_substep_delta_time", &cr::EpisodeSettings::max_substep_delta_time)
    .def_readwrite("max_substeps", &cr::EpisodeSettings::max_substeps)
    .def_readwrite("max_culling_distance", &cr::EpisodeSettings::max_culling_distance)
    .def_readwrite("deterministic_ragdolls", &cr::EpisodeSettings::deterministic_ragdolls)
    .add_property("fixed_delta_seconds",
        +[](const cr::EpisodeSettings &self) {
          return OptionalToPyObject(self.fixed_delta_seconds);
        },
        +[](cr::EpisodeSettings &self, object value) {
          double fds = (value == object{} ? 0.0 : extract<double>(value));
          self.fixed_delta_seconds = fds > 0.0 ? fds : std::optional<double>{};
        })
    .def_readwrite("tile_stream_distance", &cr::EpisodeSettings::tile_stream_distance)
    .def_readwrite("actor_active_distance", &cr::EpisodeSettings::actor_active_distance)
    .def_readwrite("spectator_as_ego", &cr::EpisodeSettings::spectator_as_ego)
    .def_readwrite("adjust_signs_height_to_ground", &cr::EpisodeSettings::adjust_signs_height_to_ground)
    .def_readwrite("deterministic_collisions", &cr::EpisodeSettings::deterministic_collisions)
    .def_readwrite("snapshot_builder", &cr::EpisodeSettings::snapshot_builder)
    .def("__eq__", &cr::EpisodeSettings::operator==)
    .def("__ne__", &cr::EpisodeSettings::operator!=)
    .def(self_ns::str(self_ns::self))
  ;

  class_<cr::EnvironmentObject>("EnvironmentObject", no_init)
    .def_readwrite("transform", &cr::EnvironmentObject::transform)
    .def_readwrite("bounding_box", &cr::EnvironmentObject::bounding_box)
    .def_readwrite("id", &cr::EnvironmentObject::id)
    .def_readwrite("name", &cr::EnvironmentObject::name)
    .def_readwrite("type", &cr::EnvironmentObject::type)
    .def(self_ns::str(self_ns::self))
  ;

  enum_<cr::AttachmentType>("AttachmentType")
    .value("Rigid", cr::AttachmentType::Rigid)
    .value("SpringArm", cr::AttachmentType::SpringArm)
    .value("SpringArmGhost", cr::AttachmentType::SpringArmGhost)
  ;

  enum_<cr::CityObjectLabel>("CityObjectLabel")
    .value("NONE", cr::CityObjectLabel::None)
    .value("Buildings", cr::CityObjectLabel::Buildings)
    .value("Fences", cr::CityObjectLabel::Fences)
    .value("Other", cr::CityObjectLabel::Other)
    .value("Pedestrians", cr::CityObjectLabel::Pedestrians)
    .value("Poles", cr::CityObjectLabel::Poles)
    .value("RoadLines", cr::CityObjectLabel::RoadLines)
    .value("Roads", cr::CityObjectLabel::Roads)
    .value("Sidewalks", cr::CityObjectLabel::Sidewalks)
    .value("TrafficSigns", cr::CityObjectLabel::TrafficSigns)
    .value("Vegetation", cr::CityObjectLabel::Vegetation)
    .value("Car", cr::CityObjectLabel::Car)
    .value("Walls", cr::CityObjectLabel::Walls)
    .value("Sky", cr::CityObjectLabel::Sky)
    .value("Ground", cr::CityObjectLabel::Ground)
    .value("Bridge", cr::CityObjectLabel::Bridge)
    .value("RailTrack", cr::CityObjectLabel::RailTrack)
    .value("GuardRail", cr::CityObjectLabel::GuardRail)
    .value("TrafficLight", cr::CityObjectLabel::TrafficLight)
    .value("Static", cr::CityObjectLabel::Static)
    .value("Dynamic", cr::CityObjectLabel::Dynamic)
    .value("Water", cr::CityObjectLabel::Water)
    .value("Terrain", cr::CityObjectLabel::Terrain)
    .value("Truck", cr::CityObjectLabel::Truck)
    .value("Motorcycle", cr::CityObjectLabel::Motorcycle)
    .value("Bicycle", cr::CityObjectLabel::Bicycle)
    .value("Bus", cr::CityObjectLabel::Bus)
    .value("Rider", cr::CityObjectLabel::Rider)
    .value("Train", cr::CityObjectLabel::Train)
    .value("Rock", cr::CityObjectLabel::Rock)
    .value("Any", cr::CityObjectLabel::Any)
  ;

  class_<cr::GnssSatellite, std::shared_ptr<cr::GnssSatellite>>("GnssSatellite", no_init)
    .def("__init__", make_constructor(&MakeGnssSatellite, default_call_policies(),
        (arg("id"), arg("azimuth")=object(), arg("elevation")=object(), arg("ecef")=object(),
         arg("range")=20200e3)))
    .def_readonly("id", &cr::GnssSatellite::id)
    .def_readonly("azimuth", &cr::GnssSatellite::azimuth)
    .def_readonly("elevation", &cr::GnssSatellite::elevation)
    .def_readonly("range", &cr::GnssSatellite::range)
    .add_property("ecef", &GnssSatelliteEcef)
    .def(self_ns::str(self_ns::self))
  ;

  class_<cr::LabelledPoint>("LabelledPoint", no_init)
    .def_readonly("location", &cr::LabelledPoint::_location)
    .def_readonly("label", &cr::LabelledPoint::_label)
  ;

  enum_<cr::MapLayer> map_layer("MapLayer");
  map_layer
    .value("NONE", cr::MapLayer::None)
    .value("Buildings", cr::MapLayer::Buildings)
    .value("Decals", cr::MapLayer::Decals)
    .value("Foliage", cr::MapLayer::Foliage)
    .value("Ground", cr::MapLayer::Ground)
    .value("ParkedVehicles", cr::MapLayer::ParkedVehicles)
    .value("Particles", cr::MapLayer::Particles)
    .value("Props", cr::MapLayer::Props)
    .value("StreetLights", cr::MapLayer::StreetLights)
    .value("Walls", cr::MapLayer::Walls)
    .value("All", cr::MapLayer::All)
  ;
  // Combining layers gives a MapLayer (see MapLayerBinary).
  map_layer.attr("__or__") = make_function(&MapLayerOr);
  map_layer.attr("__ror__") = make_function(&MapLayerOr);
  map_layer.attr("__and__") = make_function(&MapLayerAnd);
  map_layer.attr("__rand__") = make_function(&MapLayerAnd);
  map_layer.attr("__xor__") = make_function(&MapLayerXor);
  map_layer.attr("__rxor__") = make_function(&MapLayerXor);
  map_layer.attr("__invert__") = make_function(&MapLayerInvert);

  enum_<cr::MaterialParameter>("MaterialParameter")
    .value("Normal", cr::MaterialParameter::Tex_Normal)
    .value("AO_Roughness_Metallic_Emissive", cr::MaterialParameter::Tex_Ao_Roughness_Metallic_Emissive)
    .value("Diffuse", cr::MaterialParameter::Tex_Diffuse)
    .value("Emissive", cr::MaterialParameter::Tex_Emissive)
  ;

  class_<cr::TextureColor>("TextureColor")
    .def(init<uint32_t, uint32_t>())
    .add_property("width", &cr::TextureColor::GetWidth)
    .add_property("height", &cr::TextureColor::GetHeight)
    .def("set_dimensions", &cr::TextureColor::SetDimensions)
    .def("get", +[](const cr::TextureColor &self, int x, int y) -> csd::Color{
      return self.At(static_cast<uint32_t>(x), static_cast<uint32_t>(y));
    })
    .def("set", +[](cr::TextureColor &self, int x, int y, csd::Color& value) {
      self.At(static_cast<uint32_t>(x), static_cast<uint32_t>(y)) = value;
    })
  ;

  class_<cr::TextureFloatColor>("TextureFloatColor")
    .def(init<uint32_t, uint32_t>())
    .add_property("width", &cr::TextureFloatColor::GetWidth)
    .add_property("height", &cr::TextureFloatColor::GetHeight)
    .def("set_dimensions", &cr::TextureFloatColor::SetDimensions)
    .def("get", +[](const cr::TextureFloatColor &self, int x, int y) -> cr::FloatColor{
      return self.At(static_cast<uint32_t>(x), static_cast<uint32_t>(y));
    })
    .def("set", +[](cr::TextureFloatColor &self, int x, int y, cr::FloatColor& value) {
      self.At(static_cast<uint32_t>(x), static_cast<uint32_t>(y)) = value;
    })
  ;

#define SPAWN_ACTOR_WITHOUT_GIL(fn) +[]( \
        cc::World &self, \
        const cc::ActorBlueprint &blueprint, \
        const cg::Transform &transform, \
        cc::Actor *parent, \
        cr::AttachmentType attachment_type) { \
      carla::PythonUtil::ReleaseGIL unlock; \
      return self.fn(blueprint, transform, parent, attachment_type); \
    }, \
    ( \
      arg("blueprint"), \
      arg("transform"), \
      arg("attach_to")=carla::SharedPtr<cc::Actor>(), \
      arg("attachment_type")=cr::AttachmentType::Rigid)

  class_<cc::World>("World", no_init)
    .add_property("id", &cc::World::GetId)
    .add_property("debug", &cc::World::MakeDebugHelper)
    .def("load_map_layer", CONST_CALL_WITHOUT_GIL_1(cc::World, LoadLevelLayer, cr::MapLayer), arg("map_layers"))
    .def("unload_map_layer", CONST_CALL_WITHOUT_GIL_1(cc::World, UnloadLevelLayer, cr::MapLayer), arg("map_layers"))
    .def("get_blueprint_library", CONST_CALL_WITHOUT_GIL(cc::World, GetBlueprintLibrary))
    .def("get_vehicles_light_states", &GetVehiclesLightStates)
    .def("get_map", CONST_CALL_WITHOUT_GIL(cc::World, GetMap))
    .def("get_random_location_from_navigation", CALL_RETURNING_OPTIONAL_WITHOUT_GIL(cc::World, GetRandomLocationFromNavigation))
    .def("get_spectator", CONST_CALL_WITHOUT_GIL(cc::World, GetSpectator))
    .def("get_settings", CONST_CALL_WITHOUT_GIL(cc::World, GetSettings))
    .def("apply_settings", &ApplySettings, (arg("settings"), arg("seconds")=0.0))
    .def("get_weather", CONST_CALL_WITHOUT_GIL(cc::World, GetWeather))
    .def("set_weather", &cc::World::SetWeather)
    .def("set_sky_light_map", &SetSkyLightMap,
        (arg("width"), arg("height"), arg("pixels"), arg("intensity")=1.0f, arg("face_size")=512))
    .def("set_sky_light_map", &SetSkyLightMapTexture,
        (arg("panorama"), arg("intensity")=1.0f, arg("face_size")=512))
    .def("clear_sky_light_map", CALL_WITHOUT_GIL(cc::World, ClearSkyLightMap))
    .def("has_sky_light_map", CONST_CALL_WITHOUT_GIL(cc::World, HasSkyLightMap))
    .def("get_imu_sensor_gravity", CONST_CALL_WITHOUT_GIL(cc::World, GetIMUSensorGravity))
    .def("set_imu_sensor_gravity", &cc::World::SetIMUSensorGravity, (arg("gravity")))
    .def("is_weather_enabled", CONST_CALL_WITHOUT_GIL(cc::World, IsWeatherEnabled))
    .def("get_snapshot", &cc::World::GetSnapshot)
    .def("get_actor", CONST_CALL_WITHOUT_GIL_1(cc::World, GetActor, carla::ActorId), (arg("actor_id")))
    .def("get_actors", CONST_CALL_WITHOUT_GIL(cc::World, GetActors))
    .def("get_actors", &GetActorsById, (arg("actor_ids")))
    .def("get_static_actors", CONST_CALL_WITHOUT_GIL(cc::World, GetStaticActors))
    .def("spawn_actor", SPAWN_ACTOR_WITHOUT_GIL(SpawnActor))
    .def("try_spawn_actor", SPAWN_ACTOR_WITHOUT_GIL(TrySpawnActor))
    .def("wait_for_tick", &WaitForTick, (arg("seconds")=0.0))
    .def("on_tick", &OnTick, (arg("callback")))
    .def("remove_on_tick", &cc::World::RemoveOnTick, (arg("callback_id")))
    .def("tick", &Tick, (arg("seconds")=0.0))
    .def("set_pedestrians_cross_factor", CALL_WITHOUT_GIL_1(cc::World, SetPedestriansCrossFactor, float), (arg("percentage")))
    .def("set_pedestrians_seed", CALL_WITHOUT_GIL_1(cc::World, SetPedestriansSeed, unsigned int), (arg("seed")))
    .def("get_traffic_sign", CONST_CALL_WITHOUT_GIL_1(cc::World, GetTrafficSign, cc::Landmark), arg("landmark"))
    .def("get_traffic_light", CONST_CALL_WITHOUT_GIL_1(cc::World, GetTrafficLight, cc::Landmark), arg("landmark"))
    .def("get_traffic_light_from_opendrive_id", CONST_CALL_WITHOUT_GIL_1(cc::World, GetTrafficLightFromOpenDRIVE, const carla::road::SignId&), arg("traffic_light_id"))
    .def("get_traffic_lights_from_waypoint", CALL_RETURNING_LIST_2(cc::World, GetTrafficLightsFromWaypoint, const cc::Waypoint&, double), (arg("waypoint"), arg("distance")))
    .def("get_traffic_lights_in_junction", CALL_RETURNING_LIST_1(cc::World, GetTrafficLightsInJunction, carla::road::JuncId), (arg("junction_id")))
    .def("reset_all_traffic_lights", CALL_WITHOUT_GIL(cc::World, ResetAllTrafficLights))
    .def("spawn_custom_mesh", &SpawnCustomMesh,
        (arg("vertices"), arg("triangles"), arg("material")="grass"))
    .def("freeze_all_traffic_lights", CALL_WITHOUT_GIL_1(cc::World, FreezeAllTrafficLights, bool), (arg("frozen")))
    .def("get_level_bbs", &GetLevelBBs, (arg("bb_type")=cr::CityObjectLabel::Any))
    .def("get_environment_objects", &GetEnvironmentObjects, (arg("object_type")=cr::CityObjectLabel::Any))
    .def("enable_environment_objects", &EnableEnvironmentObjects, (arg("env_objects_ids"), arg("enable")))
    .def("cast_ray", CALL_RETURNING_LIST_2(cc::World, CastRay, cg::Location, cg::Location), (arg("initial_location"), arg("final_location")))
    .def("load_gnss_ephemeris", &LoadGnssEphemeris, (arg("path")))
    .def("clear_gnss_ephemeris", CONST_CALL_WITHOUT_GIL(cc::World, ClearGnssEphemeris))
    .def("set_gnss_satellites", &SetGnssSatellites, (arg("satellites")))
    .def("get_gnss_satellites", CALL_RETURNING_LIST(cc::World, GetGnssSatellites))
    .def("set_gnss_epoch", &SetGnssEpoch, (arg("epoch")))
    .def("get_gnss_epoch", &GetGnssEpoch)
    .def("project_point", CALL_RETURNING_OPTIONAL_3(cc::World, ProjectPoint, cg::Location, cg::Vector3D, float), (arg("location"), arg("direction"), arg("search_distance")=10000.f))
    .def("ground_projection", CALL_RETURNING_OPTIONAL_2(cc::World, GroundProjection, cg::Location, float), (arg("location"), arg("search_distance")=10000.f))
    .def("get_names_of_all_objects", CALL_RETURNING_LIST(cc::World, GetNamesOfAllObjects))
    .def("get_publish_tf", &cc::World::GetPublishTF)
    .def("set_publish_tf", &cc::World::SetPublishTF, (arg("publish_tf")))
    .def("get_ego_spawn_points", CALL_RETURNING_LIST(cc::World, GetEgoSpawnPoints))
    .def("get_lightmanager", CONST_CALL_WITHOUT_GIL(cc::World, GetLightManager))
    
    // All of this is deprecated:
    .def("apply_color_texture_to_object", &cc::World::ApplyColorTextureToObject, (arg("object_name"), arg("material_parameter"), arg("texture")))
    .def("apply_float_color_texture_to_object", &cc::World::ApplyFloatColorTextureToObject, (arg("object_name"), arg("material_parameter"), arg("texture")))
    .def("apply_textures_to_object", &cc::World::ApplyTexturesToObject, (arg("object_name"), arg("diffuse_texture"), arg("emissive_texture"), arg("normal_texture"), arg("ao_roughness_metallic_emissive_texture")))
    .def("apply_color_texture_to_objects", +[](cc::World &self, boost::python::list &list, const cr::MaterialParameter& parameter, const cr::TextureColor& Texture) {
        self.ApplyColorTextureToObjects(PyListToVector<std::string>(list), parameter, Texture);
      }, (arg("objects_name_list"), arg("material_parameter"), arg("texture")))
    .def("apply_float_color_texture_to_objects", +[](cc::World &self, boost::python::list &list, const cr::MaterialParameter& parameter, const cr::TextureFloatColor& Texture) {
        self.ApplyFloatColorTextureToObjects(PyListToVector<std::string>(list), parameter, Texture);
      }, (arg("objects_name_list"), arg("material_parameter"), arg("texture")))
    .def("apply_textures_to_objects", +[](cc::World &self, boost::python::list &list, const cr::TextureColor& diffuse_texture, const cr::TextureFloatColor& emissive_texture, const cr::TextureFloatColor& normal_texture, const cr::TextureFloatColor& ao_roughness_metallic_emissive_texture) {
        self.ApplyTexturesToObjects(PyListToVector<std::string>(list), diffuse_texture, emissive_texture, normal_texture, ao_roughness_metallic_emissive_texture);
      }, (arg("objects_name_list"), arg("diffuse_texture"), arg("emissive_texture"), arg("normal_texture"), arg("ao_roughness_metallic_emissive_texture")))

    .def(self_ns::str(self_ns::self))
  ;

#undef SPAWN_ACTOR_WITHOUT_GIL

  class_<cc::DebugHelper>("DebugHelper", no_init)
    .def("draw_point", &cc::DebugHelper::DrawPoint,
        (arg("location"),
         arg("size")=0.1f,
         arg("color")=cc::DebugHelper::Color(255u, 0u, 0u),
         arg("life_time")=-1.0f,
         arg("persistent_lines")=true))
    .def("draw_line", &cc::DebugHelper::DrawLine,
        (arg("begin"),
         arg("end"),
         arg("thickness")=0.1f,
         arg("color")=cc::DebugHelper::Color(255u, 0u, 0u),
         arg("life_time")=-1.0f,
         arg("persistent_lines")=true))
    .def("draw_arrow", &cc::DebugHelper::DrawArrow,
        (arg("begin"),
         arg("end"),
         arg("thickness")=0.1f,
         arg("arrow_size")=0.1f,
         arg("color")=cc::DebugHelper::Color(255u, 0u, 0u),
         arg("life_time")=-1.0f,
         arg("persistent_lines")=true))
    .def("draw_box", &cc::DebugHelper::DrawBox,
        (arg("box"),
         arg("rotation"),
         arg("thickness")=0.1f,
         arg("color")=cc::DebugHelper::Color(255u, 0u, 0u),
         arg("life_time")=-1.0f,
         arg("persistent_lines")=true))
    .def("draw_string", &cc::DebugHelper::DrawString,
        (arg("location"),
         arg("text"),
         arg("draw_shadow")=false,
         arg("color")=cc::DebugHelper::Color(255u, 0u, 0u),
         arg("life_time")=-1.0f,
         arg("persistent_lines")=true))
    .def("clear_debug_shape", &cc::DebugHelper::ClearDebugShape)
    .def("clear_debug_string", &cc::DebugHelper::ClearDebugString)
  ;
}
