// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include <carla/ThreadGroup.h>

#include <boost/asio/executor_work_guard.hpp>
#include <boost/asio/io_context.hpp>

// This is required for low level to properly stop the threads in case of
// exception/assert.
class io_context_running {
public:

  boost::asio::io_context service;

  explicit io_context_running(size_t threads = 2u)
    : _work_to_do(boost::asio::make_work_guard(service)) {
    _threads.CreateThreads(threads, [this]() { service.run(); });
  }

  ~io_context_running() {
    stop();
  }

  void stop() {
    service.stop();
    _threads.JoinAll();
  }

private:

  boost::asio::executor_work_guard<boost::asio::io_context::executor_type> _work_to_do;

  carla::ThreadGroup _threads;
};
