import $ from "jquery";

// toggles are stored through LuaUtils' generic config route
$(".toggle-button").on("click", function () {
  $.get(`/admin/LuaUtils/config/${this.id}`, function (res) {
    const button = $("#" + res.id);
    button.html(res.data);
    if (res.data === "enabled") {
      button.removeClass("bg-danger").addClass("bg-success");
    } else {
      button.removeClass("bg-success").addClass("bg-danger");
    }
  });
});
